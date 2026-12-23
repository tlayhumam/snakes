from __future__ import annotations

from datetime import timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import case, func, literal, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from .coinpayments_payouts import format_coin_amount
from .database import get_db
from .economy import wallet_mode
from .models import Deposit, LedgerEntry, Participant, Round, User, Wallet, Withdrawal
from .security import admin_user


router = APIRouter()
ActivitySource = Literal["deposit", "withdrawal", "ledger"]
ActivityMode = Literal["demo", "live"]
GAME_PAYOUT_KINDS = ("kill_reward", "bot_kill_reward", "round_cashout", "round_winner_payout")


def activity_selection(
    source: ActivitySource | None,
    status: str | None,
    mode: ActivityMode | None,
    user_id: str | None,
):
    sources = []
    if source in (None, "deposit"):
        deposits = select(
            Deposit.id, Deposit.user_id, literal("deposit").label("source"),
            case((Deposit.mode == "live", "hosted_deposit"), else_="demo_deposit").label("kind"),
            Deposit.status, Deposit.mode, Deposit.method, Deposit.amount_micros,
            literal(0).label("bonus_amount_micros"),
            literal(0).label("fee_micros"), Deposit.created_at, literal(None).label("reason"),
            literal(None).label("round_id"),
            literal(None).label("destination"), literal(None).label("payout_reference"),
            literal(False).label("automation"), literal(None).label("provider_withdrawal_id"),
            literal(None).label("provider_error"), literal(None).label("payout_currency"),
            literal(None).label("payout_address"), literal(None).label("payout_tag"),
            literal(None).label("payout_amount_units"),
        ).where(Deposit.amount_micros != 0)
        if status is not None:
            deposits = deposits.where(Deposit.status == status)
        if mode is not None:
            deposits = deposits.where(Deposit.mode == mode)
        if user_id is not None:
            deposits = deposits.where(Deposit.user_id == user_id)
        sources.append(deposits)

    if source in (None, "withdrawal"):
        withdrawals = select(
            Withdrawal.id, Withdrawal.user_id, literal("withdrawal").label("source"),
            literal("withdrawal").label("kind"), Withdrawal.status, Withdrawal.mode,
            Withdrawal.method, (-Withdrawal.amount_micros).label("amount_micros"),
            literal(0).label("bonus_amount_micros"),
            Withdrawal.fee_micros, Withdrawal.created_at, literal(None).label("reason"),
            literal(None).label("round_id"),
            Withdrawal.destination, Withdrawal.payout_reference,
            Withdrawal.automation, Withdrawal.provider_withdrawal_id, Withdrawal.provider_error,
            Withdrawal.payout_currency, Withdrawal.payout_address, Withdrawal.payout_tag,
            Withdrawal.payout_amount_units,
        ).where(Withdrawal.amount_micros != 0)
        if status is not None:
            withdrawals = withdrawals.where(Withdrawal.status == status)
        if user_id is not None:
            withdrawals = withdrawals.where(Withdrawal.user_id == user_id)
        if mode is not None:
            withdrawals = withdrawals.where(Withdrawal.mode == mode)
        sources.append(withdrawals)

    if source in (None, "ledger") and status in (None, "completed"):
        # Source records carry the current deposit or withdrawal status. Suppress only their
        # exact ledger mirrors so a historical orphan remains visible in the history.
        has_deposit = select(Deposit.id).where(
            Deposit.id == func.substr(LedgerEntry.idempotency_key, len("deposit:") + 1),
            Deposit.user_id == LedgerEntry.user_id,
            Deposit.mode == LedgerEntry.mode,
        ).exists()
        has_withdrawal = select(Withdrawal.id).where(
            Withdrawal.id == func.substr(LedgerEntry.idempotency_key, len("withdrawal:") + 1),
            Withdrawal.user_id == LedgerEntry.user_id,
            Withdrawal.mode == LedgerEntry.mode,
        ).exists()
        ledger = select(
            LedgerEntry.id, LedgerEntry.user_id, literal("ledger").label("source"),
            LedgerEntry.kind, literal("completed").label("status"), LedgerEntry.mode,
            literal(None).label("method"), LedgerEntry.amount_micros, LedgerEntry.bonus_amount_micros,
            literal(0).label("fee_micros"), LedgerEntry.created_at,
            case((
                LedgerEntry.kind == "admin_wallet_adjustment", LedgerEntry.details["reason"].as_string(),
            )).label("reason"),
            LedgerEntry.round_id,
            literal(None).label("destination"), literal(None).label("payout_reference"),
            literal(False).label("automation"), literal(None).label("provider_withdrawal_id"),
            literal(None).label("provider_error"), literal(None).label("payout_currency"),
            literal(None).label("payout_address"), literal(None).label("payout_tag"),
            literal(None).label("payout_amount_units"),
        ).where(
            LedgerEntry.amount_micros != 0,
            ~(LedgerEntry.kind.in_(["demo_deposit", "coinpayments_deposit"]) & LedgerEntry.idempotency_key.startswith("deposit:") & has_deposit),
            ~((LedgerEntry.kind == "withdrawal_hold") & LedgerEntry.idempotency_key.startswith("withdrawal:") & has_withdrawal),
        )
        if user_id is not None:
            ledger = ledger.where(LedgerEntry.user_id == user_id)
        if mode is not None:
            ledger = ledger.where(LedgerEntry.mode == mode)
        sources.append(ledger)

    if not sources:
        return None
    return (sources[0] if len(sources) == 1 else union_all(*sources)).subquery()


def utc_date(value):
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def activity_payload(row) -> dict:
    bonus = row["bonus_amount_micros"]
    cash = row["amount_micros"] - bonus
    balance_type = "mixed" if cash and bonus else "bonus" if bonus else "cash"
    payout_amount_units = row["payout_amount_units"]
    return {
        **row, "created_at": utc_date(row["created_at"]),
        "cash_amount_micros": cash, "balance_type": balance_type,
        "payout_amount": format_coin_amount(payout_amount_units) if payout_amount_units is not None else None,
    }


async def activity_page(
    db: AsyncSession, *, source: ActivitySource | None = None, status: str | None = None,
    mode: ActivityMode | None = None, user_id: str | None = None, q: str = "", limit: int, offset: int = 0,
    include_count: bool = True,
) -> dict:
    activity = activity_selection(source, status, mode, user_id)
    if activity is None:
        return {"transactions": [], "total": 0}
    query = select(activity, User.snk_id, User.display_name, User.email, User.phone).outerjoin(
        User, User.id == activity.c.user_id,
    )
    if term := q.strip():
        query = query.where(or_(*(
            field.contains(term, autoescape=True) for field in (
                User.snk_id, User.display_name, User.email, User.phone, activity.c.id, activity.c.round_id,
            )
        )))
    total = await db.scalar(select(func.count()).select_from(query.subquery())) if include_count else None
    rows = (await db.execute(
        query.order_by(activity.c.created_at.desc(), activity.c.source, activity.c.id.desc()).offset(offset).limit(limit)
    )).mappings()
    return {
        "transactions": [activity_payload(row) for row in rows],
        "total": total,
    }


@router.get("/api/admin/transactions")
async def admin_transactions(
    response: Response,
    q: Annotated[str, Query(max_length=100)] = "",
    source: ActivitySource | None = None,
    status: Annotated[str | None, Query(min_length=1, max_length=20)] = None,
    mode: ActivityMode | None = None,
    user_id: Annotated[str | None, Query(min_length=1, max_length=36)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    _: User = Depends(admin_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return await activity_page(db, source=source, status=status, mode=mode, user_id=user_id, q=q, limit=limit, offset=offset)


def amount_total(condition, amount, label: str):
    return func.coalesce(func.sum(case((condition, amount), else_=0)), 0).label(label)


async def user_lifetime_stats(db: AsyncSession, user_id: str) -> dict:
    mode = wallet_mode()
    deposit_totals = (await db.execute(select(
        amount_total(Deposit.mode == "demo", Deposit.amount_micros, "demo_deposits_micros"),
        amount_total(Deposit.mode == "live", Deposit.amount_micros, "hosted_deposits_micros"),
    ).where(Deposit.user_id == user_id, Deposit.status == "completed"))).mappings().one()
    withdrawal_totals = (await db.execute(select(
        amount_total(Withdrawal.status == "approved", Withdrawal.amount_micros, "approved_withdrawals_micros"),
        amount_total(Withdrawal.status.in_(["pending", "queued", "submitting", "submitted", "needs_review"]), Withdrawal.amount_micros, "pending_withdrawals_micros"),
    ).where(Withdrawal.user_id == user_id, Withdrawal.mode == mode))).mappings().one()
    amount, bonus = LedgerEntry.amount_micros, LedgerEntry.bonus_amount_micros
    cash = amount - bonus
    manual = LedgerEntry.kind == "admin_wallet_adjustment"
    credit = manual & (amount > 0)
    debit = manual & (amount < 0)
    payout = LedgerEntry.kind.in_(GAME_PAYOUT_KINDS)
    ledger_totals = (await db.execute(select(
        amount_total(credit, cash, "manual_credits_micros"),
        amount_total(debit, -cash, "manual_debits_micros"),
        amount_total(payout, cash, "player_payouts_micros"),
        amount_total(credit, bonus, "promo_manual_credits_micros"),
        amount_total(debit, -bonus, "promo_manual_debits_micros"),
        amount_total(payout, bonus, "promo_player_payouts_micros"),
    ).where(LedgerEntry.user_id == user_id, LedgerEntry.mode == mode))).mappings().one()
    game_totals = (await db.execute(select(
        func.count(Participant.id).label("rounds_played"),
        func.coalesce(func.sum(Participant.kills), 0).label("kills"),
        func.count(case((
            (Round.state == "complete") & (Participant.state == "survived"), Participant.id,
        ))).label("rounds_won"),
    ).join(Round, Round.id == Participant.round_id).where(
        Participant.user_id == user_id, Round.started_at.is_not(None), Round.mode == mode,
    ))).mappings().one()
    referral_totals = (await db.execute(select(
        func.count(User.id).label("referred_accounts"), func.count(User.referral_activated_at).label("active_referrals"),
    ).where(User.referred_by_id == user_id))).mappings().one()
    return {
        key: int(value)
        for result in (deposit_totals, withdrawal_totals, ledger_totals, game_totals, referral_totals)
        for key, value in result.items()
    }


@router.get("/api/admin/users/{user_id}")
async def admin_user_detail(
    user_id: str,
    response: Response,
    _: User = Depends(admin_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    result = (await db.execute(
        select(User, Wallet).outerjoin(Wallet, Wallet.user_id == User.id).where(User.id == user_id)
    )).one_or_none()
    if result is None:
        raise HTTPException(404, "المستخدم غير موجود")
    user, wallet = result
    response.headers["Cache-Control"] = "no-store"
    wallet_fields = (
        "balance_micros", "bonus_balance_micros", "locked_micros", "hosted_deposit_micros", "spins",
        "store_vouchers", "snk_coin_micros", "permanent_score_micros",
    )
    stats = await user_lifetime_stats(db, user.id)
    activity = await activity_page(db, user_id=user.id, limit=10, include_count=False)
    return {
        "user": {
            "id": user.id, "snk_id": user.snk_id, "email": user.email, "phone": user.phone,
            "display_name": user.display_name, "role": user.role, "created_at": utc_date(user.created_at),
            "has_funded": user.has_funded,
        },
        "wallet": {
            **{field: getattr(wallet, field, 0) for field in wallet_fields},
            "tickets": {tier: getattr(wallet, f"tickets_{tier}", 0) for tier in ("1", "10", "100")},
            "inventory": {
                field: getattr(wallet, field, 0) for field in ("magnets", "speed_boosts", "cameras", "premium_spins")
            },
        },
        "stats": stats,
        "recent_transactions": activity["transactions"],
    }
