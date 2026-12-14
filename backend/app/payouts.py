from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import coinpayments_payouts as provider
from .config import get_settings
from .database import SessionLocal
from .economy import add_ledger, locked_wallet
from .models import AppSetting, AuditEvent, User, Wallet, Withdrawal, WithdrawalQuote
from .schemas import WithdrawalQuoteInput
from .transactions import run_transaction

logger = logging.getLogger(__name__)
QUOTE_TTL_SECONDS = 120
MAX_RATE_AGE_SECONDS = 3600
IPN_PATH = "/api/withdrawals/coinpayments/ipn"
ACTIVE_STATUSES = {"queued", "submitting", "submitted", "needs_review"}
catalog_lock = asyncio.Lock()
catalog_cache = None


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def automatic_enabled() -> bool:
    settings = get_settings()
    return settings.live_payments_enabled and settings.auto_withdrawals_enabled


def credentials():
    configured = provider.credentials_for(get_settings())
    if configured is None:
        raise HTTPException(503, "السحب الآلي غير متاح حالياً")
    return configured


async def policy(db: AsyncSession) -> tuple[int, int, bool]:
    row = await db.get(AppSetting, "core")
    core = row.value if row and isinstance(row.value, dict) else {}
    minimum = core.get("min_withdrawal_cents", 500)
    fee = core.get("withdrawal_fee_bps", 0)
    return (
        max(500, minimum if type(minimum) is int else 500),
        fee if type(fee) is int and 0 <= fee <= 3000 else 0,
        core.get("coinpayments_enabled") is not False,
    )


async def catalog() -> tuple[dict, dict]:
    global catalog_cache
    async with catalog_lock:
        if catalog_cache and time.monotonic() - catalog_cache[0] < 30:
            return catalog_cache[1], catalog_cache[2]
        configured = credentials()
        try:
            rates, balances = await asyncio.gather(
                provider.fetch_rates(configured), provider.fetch_balances(configured),
            )
        except (provider.ProviderRejected, provider.ProviderUnavailable):
            raise HTTPException(503, "تعذّر تحميل عملات السحب. حاول مجدداً.") from None
        catalog_cache = (time.monotonic(), rates, balances)
        return rates, balances


def supported(rate: provider.CoinRate) -> bool:
    return (
        not rate.is_fiat and rate.status == "online" and rate.supports_wallet
        and len(rate.currency) <= 24
        and rate.rate_btc > 0 and "test" not in rate.name.lower()
        and rate.currency not in {"LTCT", "BTCT", "ETHR", "DOGET"}
    )


async def payout_options(db: AsyncSession) -> dict:
    minimum, fee, enabled = await policy(db)
    if not automatic_enabled():
        return {"automation_enabled": False, "currencies": [], "min_withdrawal_cents": minimum, "fee_bps": fee}
    if not enabled:
        raise HTTPException(503, "السحب غير متاح حالياً")
    rates, balances = await catalog()
    currencies = [{
        "code": rate.currency, "name": rate.name,
        "network": rate.currency.split(".", 1)[1] if "." in rate.currency else rate.name,
        "destination_tag_supported": rate.requires_destination_tag,
    } for rate in rates.values() if supported(rate) and balances.get(rate.currency, 0) > 0]
    return {
        "automation_enabled": True, "currencies": sorted(currencies, key=lambda item: item["code"]),
        "min_withdrawal_cents": minimum, "fee_bps": fee,
    }


async def make_quote(db: AsyncSession, user: User, payload: WithdrawalQuoteInput) -> dict:
    if not automatic_enabled():
        raise HTTPException(409, "السحب الآلي غير مفعّل")
    minimum, fee_bps, enabled = await policy(db)
    if not enabled:
        raise HTTPException(503, "السحب غير متاح حالياً")
    if payload.amount_cents < minimum:
        raise HTTPException(422, f"الحد الأدنى للسحب ${minimum / 100:.2f}")
    wallet = await db.get(Wallet, user.id)
    gross = payload.amount_cents * 10_000
    if not wallet or gross > wallet.balance_micros:
        raise HTTPException(409, "الرصيد المتاح غير كافٍ للسحب")
    rates, balances = await catalog()
    rate = rates.get(payload.currency)
    if rate is None or not supported(rate):
        raise HTTPException(422, "اختر عملة وشبكة سحب متاحة")
    if payload.destination_tag and not rate.requires_destination_tag:
        raise HTTPException(422, "العملة المختارة لا تدعم رمز الوجهة")
    try:
        price = provider.build_quote(
            rates, currency=payload.currency, gross_micros=gross,
            platform_fee_micros=gross * fee_bps // 10_000,
            now=int(time.time()), ttl_seconds=QUOTE_TTL_SECONDS,
            max_rate_age_seconds=MAX_RATE_AGE_SECONDS,
        )
    except provider.QuoteUnavailable:
        raise HTTPException(422, "تعذّر تسعير السحب لهذه العملة أو المبلغ. اختر عملة أخرى.") from None
    if balances.get(payload.currency, 0) < price.coin_units:
        raise HTTPException(503, "رصيد التحويل المتاح لهذه العملة غير كافٍ حالياً")
    row = WithdrawalQuote(
        user_id=user.id, amount_micros=gross, fee_micros=price.platform_fee_micros,
        payout_currency=payload.currency, payout_address=payload.address,
        payout_tag=payload.destination_tag, payout_amount_units=price.coin_units,
        payout_fee_units=price.network_fee_units, payout_rate_usd=price.usd_per_coin,
        expires_at=datetime.fromtimestamp(price.expires_at, timezone.utc),
    )
    db.add(row)
    await db.flush()
    await db.commit()
    return {
        "id": row.id, "amount_micros": gross, "fee_micros": row.fee_micros,
        "currency": row.payout_currency, "address": row.payout_address, "destination_tag": row.payout_tag,
        "coin_amount": price.coin_amount, "network_fee": price.network_fee,
        "receive_amount": price.net_coin_amount, "expires_at": row.expires_at,
        "network_fee_paid_by": "receiver",
    }


async def refund(db: AsyncSession, withdrawal_id: str, reason: str, *, only_queued: bool = False) -> None:
    row = await db.get(Withdrawal, withdrawal_id, with_for_update=True)
    if not row or not row.automation or row.status not in ACTIVE_STATUSES:
        return
    if only_queued and row.status != "queued":
        return
    wallet = await locked_wallet(db, row.user_id)
    if wallet.locked_micros < row.amount_micros:
        raise RuntimeError("Withdrawal hold does not match the reserved funds")
    wallet.locked_micros -= row.amount_micros
    wallet.balance_micros += row.amount_micros
    row.status = "rejected"
    row.provider_error = reason
    row.updated_at = now_utc()
    add_ledger(
        db, user_id=row.user_id, kind="withdrawal_refund", amount_micros=row.amount_micros,
        key=f"withdrawal-refund:{row.id}", mode=row.mode, details={"withdrawal_id": row.id},
    )
    db.add(AuditEvent(action="withdrawal.rejected", target_type="withdrawal", target_id=row.id,
                      details={"reason": reason, "automated": True}))


async def review(db: AsyncSession, withdrawal_id: str, reason: str) -> None:
    row = await db.get(Withdrawal, withdrawal_id, with_for_update=True)
    if row and row.automation and row.status in ACTIVE_STATUSES:
        row.status = "needs_review"
        row.provider_error = reason
        row.updated_at = now_utc()


async def claim(db: AsyncSession, withdrawal_id: str) -> Withdrawal | None:
    row = await db.get(Withdrawal, withdrawal_id, with_for_update=True)
    if not row or not row.automation or row.status != "queued":
        return None
    _, _, enabled = await policy(db)
    if not automatic_enabled() or not enabled:
        await refund(db, row.id, "automation_disabled", only_queued=True)
        return None
    quote = await db.get(WithdrawalQuote, row.quote_id)
    if not quote or utc(quote.expires_at) <= now_utc():
        await refund(db, row.id, "quote_expired")
        return None
    row.status = "submitting"
    row.submitted_at = now_utc()
    row.updated_at = now_utc()
    return row


async def bind_submission(db: AsyncSession, withdrawal_id: str, result: provider.SubmittedWithdrawal) -> None:
    row = await db.get(Withdrawal, withdrawal_id, with_for_update=True)
    if not row or not row.automation or row.status not in ACTIVE_STATUSES:
        return
    if row.provider_withdrawal_id not in {None, result.provider_id}:
        await review(db, row.id, "provider_reference_mismatch")
        return
    row.provider_withdrawal_id = result.provider_id
    row.provider_status = result.status
    row.updated_at = now_utc()
    minimum = max(1, row.payout_amount_units - row.payout_fee_units)
    if not minimum <= result.amount_units <= row.payout_amount_units:
        await review(db, row.id, "provider_amount_mismatch")
        return
    row.status = "submitted"
    row.provider_error = "confirmation_required" if result.status == 0 else None


async def apply_provider_state(db: AsyncSession, withdrawal_id: str, info: provider.WithdrawalInfo) -> None:
    row = await db.get(Withdrawal, withdrawal_id, with_for_update=True)
    if not row or not row.automation or row.status not in ACTIVE_STATUSES:
        return
    if row.provider_withdrawal_id not in {None, info.provider_id}:
        await review(db, row.id, "provider_reference_mismatch")
        return
    minimum = max(1, row.payout_amount_units - row.payout_fee_units)
    if info.currency != row.payout_currency or not minimum <= info.amount_units <= row.payout_amount_units:
        await review(db, row.id, "provider_amount_mismatch")
        return
    row.provider_withdrawal_id = info.provider_id
    row.provider_status = info.status
    row.updated_at = now_utc()
    if info.status == -1:
        await refund(db, row.id, "provider_cancelled")
        return
    if info.status != 2:
        row.status = "submitted"
        row.provider_error = "confirmation_required" if info.status == 0 else None
        return
    if info.address != row.payout_address or (row.payout_tag or None) != (info.destination_tag or None) or not info.transaction_id:
        await review(db, row.id, "provider_destination_mismatch")
        return
    wallet = await locked_wallet(db, row.user_id)
    if wallet.locked_micros < row.amount_micros:
        raise RuntimeError("Withdrawal hold does not match the reserved funds")
    wallet.locked_micros -= row.amount_micros
    row.status = "approved"
    row.payout_reference = info.transaction_id
    row.provider_error = None
    if row.fee_micros:
        add_ledger(db, user_id=None, kind="withdrawal_fee", amount_micros=row.fee_micros,
                   key=f"withdrawal-fee:{row.id}", mode=row.mode, details={"withdrawal_id": row.id})
    db.add(AuditEvent(action="withdrawal.approved", target_type="withdrawal", target_id=row.id,
                      details={"amount_micros": row.amount_micros, "automated": True,
                               "provider_withdrawal_id": info.provider_id, "payout_reference": info.transaction_id}))


async def submit_queued(withdrawal_id: str) -> None:
    async with SessionLocal() as db:
        row = await db.get(Withdrawal, withdrawal_id)
        if not row or not row.automation or row.status != "queued":
            return
        if not automatic_enabled():
            await run_transaction(lambda session: refund(session, withdrawal_id, "automation_disabled", only_queued=True))
            return
        quote = await db.get(WithdrawalQuote, row.quote_id)
        if not quote or utc(quote.expires_at) <= now_utc():
            await run_transaction(lambda session: refund(session, withdrawal_id, "quote_expired", only_queued=True))
            return
        currency, coin_units, fee_units = row.payout_currency, row.payout_amount_units, row.payout_fee_units
    configured = provider.credentials_for(get_settings())
    if configured is None:
        return
    try:
        balances, rates = await asyncio.gather(
            provider.fetch_balances(configured), provider.fetch_rates(configured),
        )
    except (provider.ProviderRejected, provider.ProviderUnavailable):
        return  # Preflight is read-only. Queued requests expire without being submitted.
    rate = rates.get(currency)
    if balances.get(currency, 0) < coin_units:
        await run_transaction(lambda db: refund(db, withdrawal_id, "treasury_unavailable", only_queued=True))
        return
    if rate is None or not supported(rate) or rate.tx_fee_units != fee_units:
        await run_transaction(lambda db: refund(db, withdrawal_id, "quote_changed", only_queued=True))
        return
    row = await run_transaction(lambda db: claim(db, withdrawal_id))
    if row is None:
        return
    try:
        result = await provider.create_withdrawal(
            configured, currency=row.payout_currency, address=row.payout_address,
            coin_amount=provider.format_coin_amount(row.payout_amount_units),
            withdrawal_id=row.id, ipn_url=get_settings().frontend_origin.rstrip("/") + IPN_PATH,
            destination_tag=row.payout_tag,
        )
    except provider.ProviderRejected as error:
        await run_transaction(lambda db: refund(db, withdrawal_id, error.code))
        return
    except provider.ProviderUnavailable:
        await run_transaction(lambda db: review(db, withdrawal_id, "submission_uncertain"))
        return
    except ValueError:
        # Provider argument validation runs before its HTTP request, so no payout
        # can exist in this branch and the reserved wallet funds can be returned.
        await run_transaction(lambda db: refund(db, withdrawal_id, "invalid_destination"))
        return
    await run_transaction(lambda db: bind_submission(db, withdrawal_id, result))


async def sync_withdrawal(withdrawal_id: str) -> None:
    async with SessionLocal() as db:
        row = await db.get(Withdrawal, withdrawal_id)
        if not row or not row.automation or row.status not in ACTIVE_STATUSES or row.status == "queued":
            return
        provider_id = row.provider_withdrawal_id
        submitted_at = row.submitted_at
    # Rotate reconciliation priority even if the provider is unavailable or has no
    # matching history yet, so one unresolved payout cannot starve newer payouts.
    async def touch(db: AsyncSession):
        current = await db.get(Withdrawal, withdrawal_id, with_for_update=True)
        if current and current.status in ACTIVE_STATUSES:
            current.updated_at = now_utc()
    await run_transaction(touch)
    configured = credentials()
    try:
        if provider_id:
            info = await provider.fetch_withdrawal_info(configured, provider_id)
        else:
            newer = int(utc(submitted_at).timestamp()) - 60 if submitted_at else 0
            matches = []
            for start in range(0, 1000, 100):
                history = await provider.fetch_withdrawal_history(configured, newer=newer, limit=100, start=start)
                matches.extend(item for item in history if item.note == f"snickz-withdrawal:{withdrawal_id}")
                if len(history) < 100:
                    break
            if len(matches) != 1:
                return
            info = matches[0]
    except (provider.ProviderRejected, provider.ProviderUnavailable):
        return
    await run_transaction(lambda db: apply_provider_state(db, withdrawal_id, info))


async def recover_submitting() -> None:
    async def work(db: AsyncSession):
        rows = (await db.scalars(select(Withdrawal).where(
            Withdrawal.automation.is_(True), Withdrawal.status == "submitting",
        ).with_for_update())).all()
        for row in rows:
            row.status = "needs_review"
            row.provider_error = "submission_uncertain"
            row.updated_at = now_utc()
    await run_transaction(work)


async def worker(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            async with SessionLocal() as db:
                queued = (await db.scalars(select(Withdrawal.id).where(
                    Withdrawal.automation.is_(True), Withdrawal.status == "queued",
                ).order_by(Withdrawal.created_at, Withdrawal.id).limit(10))).all()
                watching = (await db.scalars(select(Withdrawal.id).where(
                    Withdrawal.automation.is_(True), Withdrawal.status.in_(["submitting", "submitted", "needs_review"]),
                ).order_by(Withdrawal.updated_at, Withdrawal.id).limit(10))).all()
            for identity in queued:
                try:
                    await submit_queued(identity)
                except Exception:
                    logger.exception("Could not submit an automated withdrawal")
            if provider.credentials_for(get_settings()) is not None:
                for identity in watching:
                    try:
                        await sync_withdrawal(identity)
                    except Exception:
                        logger.exception("Could not reconcile an automated withdrawal")
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Could not reconcile automated withdrawals")
        try:
            await asyncio.wait_for(stop.wait(), timeout=5)
        except TimeoutError:
            pass
