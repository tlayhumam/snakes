from __future__ import annotations

import logging
from datetime import datetime, timezone
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .coinpayments import (
    MAX_WEBHOOK_BYTES, WEBHOOK_PATH, InvoiceUnavailable, Notification,
    authentic_notification, create_hosted_invoice, merchant_for, parse_notification,
)
from .config import get_settings
from .database import get_db
from .domain import MICROS_PER_CENT, display_money
from .economy import add_ledger, locked_wallet
from .models import AppSetting, AuditEvent, Deposit, LedgerEntry, User, Wallet
from .security import admin_user, current_user
from .transactions import run_transaction

router = APIRouter()
logger = logging.getLogger(__name__)
METHODS = ("coinpayments", "shamcash", "agent")
MIN_DEPOSIT_CENTS = 1000
MAX_DEPOSIT_CENTS = 1_000_000
STATUS = Literal["creating", "pending", "completed", "cancelled", "expired", "needs_review"]


class HostedDepositInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount_cents: int = Field(strict=True, ge=MIN_DEPOSIT_CENTS, le=MAX_DEPOSIT_CENTS)
    idempotency_key: UUID


class WalletAdjustmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount_cents: int = Field(strict=True, ge=-MAX_DEPOSIT_CENTS, le=MAX_DEPOSIT_CENTS)
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=400)]
    idempotency_key: UUID


async def core_config(db: AsyncSession) -> dict:
    row = await db.get(AppSetting, "core")
    return row.value if row else {}


def configured_minimum(config: dict) -> int:
    minimum = config.get("min_deposit_cents", MIN_DEPOSIT_CENTS)
    return max(minimum, MIN_DEPOSIT_CENTS) if type(minimum) is int else MIN_DEPOSIT_CENTS


def check_deposit_amount(config: dict, amount_cents: int) -> None:
    minimum = configured_minimum(config)
    if amount_cents < minimum:
        raise HTTPException(422, f"الحد الأدنى للإيداع ${minimum / 100:.2f}")


async def check_demo_deposit(db: AsyncSession, amount_cents: int, method: str) -> None:
    config = await core_config(db)
    if config.get(f"{method}_enabled") is False:
        raise HTTPException(503, "طريقة الإيداع غير متاحة")
    check_deposit_amount(config, amount_cents)


def hosted_balance_payload(wallet: Wallet) -> dict:
    return {
        "hosted_deposit_micros": wallet.hosted_deposit_micros,
        "hosted_deposit_balance": display_money(wallet.hosted_deposit_micros),
    }


def deposit_payload(row: Deposit, *, admin: bool = False) -> dict:
    result = {
        "id": row.id,
        "user_id": row.user_id,
        "method": row.method,
        "mode": row.mode,
        "status": row.status,
        "amount_micros": row.amount_micros,
        "amount": display_money(row.amount_micros),
        "created_at": row.created_at,
    }
    if admin:
        return {**result, "provider_invoice_id": row.provider_invoice_id}
    return {**result, "checkout_url": row.checkout_url if row.status == "pending" else None}


@router.get("/api/deposits")
async def deposits(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict:
    config = await core_config(db)
    settings = get_settings()
    merchant = merchant_for(settings)
    rows = (await db.scalars(
        select(Deposit).where(Deposit.user_id == user.id).order_by(Deposit.created_at.desc(), Deposit.id.desc()).limit(50)
    )).all()
    wallet = await db.get(Wallet, user.id)
    if wallet is None:
        raise HTTPException(404, "المحفظة غير موجودة")
    methods = {}
    for method in METHODS:
        mode = "live" if settings.live_payments_enabled else "demo"
        available = config.get(f"{method}_enabled") is not False
        if settings.live_payments_enabled:
            available = available and method == "coinpayments" and merchant is not None
        methods[method] = {"mode": mode, "available": available}
    return {
        "deposits": [deposit_payload(row) for row in rows],
        "methods": methods,
        "min_deposit_cents": configured_minimum(config),
        **hosted_balance_payload(wallet),
    }


@router.post("/api/deposits/coinpayments", status_code=201)
async def start_hosted_deposit(payload: HostedDepositInput, user: User = Depends(current_user)) -> dict:
    merchant = merchant_for(get_settings())
    if merchant is None:
        raise HTTPException(503, "الإيداع عبر CoinPayments غير متاح حالياً")

    amount_micros = payload.amount_cents * MICROS_PER_CENT
    key = str(payload.idempotency_key)

    async def reserve(db: AsyncSession) -> tuple[Deposit, bool]:
        # Serialize requests for a user, but release this lock before contacting CoinPayments.
        await locked_wallet(db, user.id)
        existing = await db.scalar(select(Deposit).where(
            Deposit.user_id == user.id,
            Deposit.method == "coinpayments",
            Deposit.request_key == key,
        ))
        if existing is not None:
            if existing.amount_micros != amount_micros:
                raise HTTPException(409, "مفتاح الطلب مستخدم لمبلغ مختلف")
            return existing, False

        config = await core_config(db)
        if config.get("coinpayments_enabled") is False:
            raise HTTPException(503, "الإيداع عبر CoinPayments غير متاح حالياً")
        check_deposit_amount(config, payload.amount_cents)
        row = Deposit(user_id=user.id, method="coinpayments", mode="live", status="creating", amount_micros=amount_micros, request_key=key)
        db.add(row)
        await db.flush()
        return row, True

    deposit, create = await run_transaction(reserve)
    if not create:
        return deposit_payload(deposit)

    try:
        invoice_id, checkout_url = await create_hosted_invoice(merchant, deposit.id, payload.amount_cents)
    except InvoiceUnavailable:
        async def mark_uncertain(db: AsyncSession) -> None:
            row = await db.scalar(select(Deposit).where(Deposit.id == deposit.id).with_for_update())
            if row.status == "creating":
                row.status = "needs_review"
                db.add(AuditEvent(action="deposit.invoice_creation_uncertain", target_type="deposit", target_id=row.id))
        await run_transaction(mark_uncertain)
        logger.warning("CoinPayments invoice creation could not be verified for deposit %s", deposit.id)
        raise HTTPException(502, "تعذر تأكيد إنشاء رابط الإيداع. راجع سجل الإيداعات قبل المحاولة مجدداً.") from None

    async def save_invoice(db: AsyncSession) -> Deposit:
        row = await db.scalar(select(Deposit).where(Deposit.id == deposit.id).with_for_update())
        if row.provider_invoice_id not in {None, invoice_id}:
            raise HTTPException(409, "تعذر مطابقة الفاتورة مع الإيداع")
        row.provider_invoice_id = invoice_id
        row.checkout_url = checkout_url
        if row.status == "creating":
            row.status = "pending"
        return row

    try:
        return deposit_payload(await run_transaction(save_invoice))
    except IntegrityError:
        logger.error("Duplicate provider invoice for deposit %s", deposit.id)
        raise HTTPException(409, "تعذر مطابقة الفاتورة مع الإيداع") from None


async def apply_notification(db: AsyncSession, event: Notification) -> None:
    match = Deposit.provider_invoice_id == event.invoice_id
    if event.deposit_id is not None:
        match = Deposit.id == event.deposit_id
    row = await db.scalar(select(Deposit).where(
        Deposit.mode == "live", Deposit.method == "coinpayments", match,
    ).with_for_update())
    if row is None:
        return  # The same merchant integration can issue unrelated invoices.
    if row.provider_invoice_id and row.provider_invoice_id != event.invoice_id:
        raise HTTPException(409, "invoice reference mismatch")
    if row.status in {"completed", "cancelled", "expired"}:
        return

    row.provider_invoice_id = event.invoice_id
    if event.status == "completed":
        amount_matches = event.amount_cents is not None and event.amount_cents * MICROS_PER_CENT == row.amount_micros
        if not amount_matches or not event.fully_paid:
            if row.status != "needs_review":
                row.status = "needs_review"
                db.add(AuditEvent(action="deposit.needs_review", target_type="deposit", target_id=row.id, details={
                    "amount_matches": amount_matches, "fully_paid": event.fully_paid,
                }))
            return

        wallet = await locked_wallet(db, row.user_id)
        wallet.hosted_deposit_micros += row.amount_micros
        row.status = "completed"
        db.add(AuditEvent(action="deposit.hosted_settlement", target_type="deposit", target_id=row.id, details={
            "provider_invoice_id": event.invoice_id, "amount_micros": row.amount_micros, "user_id": row.user_id,
        }))
        return

    if row.status in {"creating", "pending"}:
        row.status = event.status


@router.post(WEBHOOK_PATH)
async def coinpayments_webhook(request: Request) -> dict:
    merchant = merchant_for(get_settings())
    if merchant is None:
        raise HTTPException(503, "provider unavailable")

    raw_body = bytearray()
    async for chunk in request.stream():
        if len(raw_body) + len(chunk) > MAX_WEBHOOK_BYTES:
            raise HTTPException(413, "notification too large")
        raw_body.extend(chunk)
    body = bytes(raw_body)
    if not authentic_notification(
        merchant,
        request.headers.get("X-CoinPayments-Client", ""),
        request.headers.get("X-CoinPayments-Timestamp", ""),
        request.headers.get("X-CoinPayments-Signature", ""),
        body,
        datetime.now(timezone.utc),
    ):
        raise HTTPException(401, "invalid notification signature")

    try:
        event = parse_notification(merchant, body)
    except (ValueError, RecursionError):
        raise HTTPException(400, "invalid notification") from None
    if event is not None:
        try:
            await run_transaction(lambda db: apply_notification(db, event))
        except IntegrityError:
            raise HTTPException(409, "duplicate invoice reference") from None
    return {"received": True}


@router.get("/api/admin/users")
async def admin_users(
    q: Annotated[str, Query(max_length=100)] = "",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    _: User = Depends(admin_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    filters = []
    if term := q.strip():
        filters.append(or_(*(
            field.contains(term, autoescape=True) for field in (User.snk_id, User.display_name, User.email, User.phone)
        )))
    total = await db.scalar(select(func.count(User.id)).where(*filters))
    rows = (await db.execute(
        select(User, Wallet).outerjoin(Wallet, Wallet.user_id == User.id).where(*filters)
        .order_by(User.created_at.desc(), User.id.desc()).offset(offset).limit(limit)
    )).all()
    users = []
    for user, wallet in rows:
        balance = wallet.balance_micros if wallet else 0
        hosted = wallet.hosted_deposit_micros if wallet else 0
        users.append({
            "id": user.id, "snk_id": user.snk_id, "email": user.email, "phone": user.phone,
            "display_name": user.display_name, "role": user.role, "balance_micros": balance,
            "balance": display_money(balance), "hosted_deposit_micros": hosted,
            "hosted_deposit_balance": display_money(hosted), "created_at": user.created_at,
        })
    return {"users": users, "total": total}


@router.get("/api/admin/deposits")
async def admin_deposits(
    status: STATUS | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    _: User = Depends(admin_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    filters = [] if status is None else [Deposit.status == status]
    total = await db.scalar(select(func.count(Deposit.id)).where(*filters))
    rows = (await db.execute(
        select(Deposit, User).join(User, User.id == Deposit.user_id).where(*filters)
        .order_by(Deposit.created_at.desc(), Deposit.id.desc()).offset(offset).limit(limit)
    )).all()
    return {"deposits": [
        {**deposit_payload(deposit, admin=True), "snk_id": user.snk_id, "display_name": user.display_name}
        for deposit, user in rows
    ], "total": total}


@router.post("/api/admin/users/{user_id}/wallet/adjustments", status_code=201)
async def adjust_wallet(user_id: str, payload: WalletAdjustmentInput, admin: User = Depends(admin_user)) -> dict:
    if payload.amount_cents == 0:
        raise HTTPException(422, "أدخل مبلغ تعديل غير صفري")

    amount_micros = payload.amount_cents * MICROS_PER_CENT
    key_material = f"{admin.id}:{user_id}:{payload.idempotency_key}".encode()
    key = f"admin-wallet:{sha256(key_material).hexdigest()}"

    async def work(db: AsyncSession) -> int:
        wallet = await locked_wallet(db, user_id)
        existing = await db.scalar(select(LedgerEntry).where(LedgerEntry.idempotency_key == key))
        if existing is not None:
            details = existing.details or {}
            if existing.amount_micros != amount_micros or details.get("reason") != payload.reason:
                raise HTTPException(409, "مفتاح الطلب مستخدم لتعديل مختلف")
            return details["balance_micros"]

        balance = wallet.balance_micros + amount_micros
        if balance < 0:
            raise HTTPException(409, "الرصيد التجريبي غير كافٍ لهذا التعديل")
        wallet.balance_micros = balance
        details = {"reason": payload.reason, "balance_micros": balance, "admin_id": admin.id}
        add_ledger(db, user_id=user_id, kind="admin_wallet_adjustment", amount_micros=amount_micros, key=key, details=details)
        db.add(AuditEvent(actor_user_id=admin.id, action="wallet.adjust_demo", target_type="wallet", target_id=user_id,
                          details={**details, "amount_micros": amount_micros, "idempotency_key": key}))
        return balance

    balance = await run_transaction(work)
    return {"user_id": user_id, "balance_micros": balance, "balance": display_money(balance), "amount_micros": amount_micros}
