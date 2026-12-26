from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Response
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from .database import get_db
from .economy import BOT_FUNDING_KIND, wallet_mode
from .models import AuditEvent, Deposit, LedgerEntry, Participant, Round, User, Wallet, Withdrawal
from .security import admin_user


router = APIRouter(prefix="/api/admin")
Period = Literal["week", "month", "all"]

TICKET_FUNDING = ("ticket_bounty_funding", "demo_ticket_bounty_funding")
PLATFORM_PROMOTIONS = (
    *TICKET_FUNDING, BOT_FUNDING_KIND, "cash_star_promo_funding", "demo_treasury_bot_bounty", "referral_commission_cost",
)
GAME_FUND = ("round_fund", "unclaimed_bounty")
WALLET_PROMOTIONS = ("registration_bonus", "roulette_reward")
PLAYER_PAYOUTS = ("round_winner_payout", "round_cashout", "kill_reward", "bot_kill_reward", "survivor_refund")
SHOP_PURCHASES = ("store_purchase", "arena_power_purchase")


def period_start(period: Period, now: datetime) -> datetime | None:
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "week":
        return today - timedelta(days=today.weekday())
    if period == "month":
        return today.replace(day=1)
    return None


def within(column, start: datetime | None, end: datetime):
    if start is None:
        return column < end
    return (column >= start) & (column < end)


def sum_if(predicate, amount):
    return func.coalesce(func.sum(case((predicate, amount), else_=0)), 0)


def count_if(predicate):
    return func.count(case((predicate, 1)))


async def aggregate(db: AsyncSession, columns: dict, *filters) -> dict[str, int]:
    statement = select(*(column.label(key) for key, column in columns.items())).where(*filters)
    row = (await db.execute(statement)).mappings().one()
    return {key: int(value) for key, value in row.items()}


def refunded_debit_kind():
    # Void refunds reference the exact original debit even across period boundaries.
    prefix = "void-refund:"
    debit = aliased(LedgerEntry)
    return select(debit.kind).where(
        LedgerEntry.idempotency_key.startswith(prefix),
        debit.id == func.substr(LedgerEntry.idempotency_key, len(prefix) + 1),
        debit.user_id == LedgerEntry.user_id,
        debit.round_id == LedgerEntry.round_id,
        debit.mode == LedgerEntry.mode,
        debit.amount_micros < 0,
    ).correlate(LedgerEntry).scalar_subquery()


def detached_seat(prefix: str):
    return select(Participant.id).where(
        LedgerEntry.idempotency_key.startswith(prefix),
        Participant.id == func.substr(LedgerEntry.idempotency_key, len(prefix) + 1),
        Participant.round_id == LedgerEntry.round_id,
        Participant.user_id.is_(None),
        Participant.is_bot.is_(False),
    ).correlate(LedgerEntry).exists()


def ledger_metrics() -> dict:
    platform = LedgerEntry.user_id.is_(None)
    wallet = LedgerEntry.user_id.is_not(None)
    kind, amount, bonus = LedgerEntry.kind, LedgerEntry.amount_micros, LedgerEntry.bonus_amount_micros
    cash = amount - bonus
    refund = wallet & (kind == "round_void_refund") & (amount > 0)
    refunded_kind = refunded_debit_kind()
    shop_revenue = (
        sum_if(wallet & kind.in_(SHOP_PURCHASES) & (amount < 0), -cash)
        - sum_if(refund & refunded_kind.in_(SHOP_PURCHASES), cash)
    )
    paid_entry = wallet & (kind == "round_entry") & (amount < 0)
    entry_refund = refund & (refunded_kind == "round_entry")
    wallet_promo = wallet & kind.in_(WALLET_PROMOTIONS) & (amount > 0)
    promo_cash_cost = kind.in_(PLATFORM_PROMOTIONS) & (cash < 0)
    promo_cash_credits = sum_if(wallet_promo, cash)
    manual = wallet & (kind == "admin_wallet_adjustment")
    entry_share = kind == "platform_entry_share"
    ticket_funding = kind.in_(TICKET_FUNDING) & (amount < 0)
    archived_ticket_funding = platform & ticket_funding & detached_seat("ticket-bounty:")
    game_fund = kind.in_(GAME_FUND)
    withdrawal_fee = kind == "withdrawal_fee"
    void_adjustment = kind == "round_void_reconciliation"
    displayed_platform = entry_share | game_fund | withdrawal_fee | promo_cash_cost | void_adjustment
    payout = wallet & kind.in_(PLAYER_PAYOUTS) & (amount > 0)
    return {
        "revenue_micros": sum_if(platform, cash) + shop_revenue - promo_cash_credits,
        "entry_share_micros": sum_if(platform & entry_share, cash),
        "game_fund_micros": sum_if(platform & game_fund, cash),
        "shop_revenue_micros": shop_revenue,
        "withdrawal_fees_micros": sum_if(platform & withdrawal_fee, cash),
        "promo_cost_micros": sum_if(platform & promo_cash_cost, -cash) + promo_cash_credits,
        "round_void_adjustment_micros": sum_if(platform & void_adjustment, cash),
        "other_revenue_adjustment_micros": sum_if(platform & ~displayed_platform, cash),
        "archived_entry_share_micros": sum_if(platform & entry_share & (cash > 0) & detached_seat("platform-entry:"), cash),
        "archived_ticket_funding_micros": sum_if(archived_ticket_funding, -cash),
        "player_payouts_micros": sum_if(payout, cash),
        "manual_credits_micros": sum_if(manual & (amount > 0), cash),
        "manual_debits_micros": sum_if(manual & (amount < 0), -cash),
        "paid_entries_count": count_if(paid_entry & (cash < 0)),
        "paid_entries_gross_micros": sum_if(paid_entry, -cash),
        "paid_entries_refund_count": count_if(entry_refund & (cash > 0)),
        "paid_entries_refund_micros": sum_if(entry_refund, cash),
        "promo_face_value_cost_micros": (
            sum_if(platform & kind.in_(PLATFORM_PROMOTIONS) & (bonus < 0), -bonus) + sum_if(wallet_promo, bonus)
        ),
        "promo_manual_credits_micros": sum_if(manual & (amount > 0), bonus),
        "promo_manual_debits_micros": sum_if(manual & (amount < 0), -bonus),
        "promo_player_payouts_micros": sum_if(payout, bonus),
        "promo_entries_micros": sum_if(paid_entry, -bonus) - sum_if(entry_refund, bonus),
        "promo_game_fund_micros": sum_if(platform & game_fund, bonus),
        "promo_archived_ticket_funding_micros": sum_if(archived_ticket_funding, -bonus),
    }


async def settlement_metrics(
    db: AsyncSession, model, event: str, prefix: str, start: datetime | None, end: datetime, *filters,
) -> dict[str, int]:
    # A decision is measured when recorded, which can be days after a request.
    settled = (
        select(AuditEvent.target_id, func.min(AuditEvent.created_at).label("settled_at"))
        .where(AuditEvent.action == event, AuditEvent.created_at < end)
        .group_by(AuditEvent.target_id)
        .subquery()
    )
    statement = select(
        func.count(model.id), func.coalesce(func.sum(model.amount_micros), 0),
    ).join(settled, model.id == settled.c.target_id).where(within(settled.c.settled_at, start, end), *filters)
    count, amount = (await db.execute(statement)).one()
    return {f"{prefix}_count": int(count), f"{prefix}_micros": int(amount)}


async def report_trend(db: AsyncSession, start: datetime, end: datetime, mode: str) -> list[dict]:
    date = func.date(LedgerEntry.created_at)
    metrics = ledger_metrics()
    statement = select(
        date.label("date"),
        metrics["revenue_micros"].label("revenue_micros"),
        metrics["player_payouts_micros"].label("player_payouts_micros"),
    ).where(within(LedgerEntry.created_at, start, end), LedgerEntry.mode == mode).group_by(date)
    rows = (await db.execute(statement)).mappings().all()
    grouped = {str(row["date"]): row for row in rows}
    trend = []
    day = start.date()
    while day <= end.date():
        iso = day.isoformat()
        data = grouped.get(iso)
        trend.append({
            "date": iso,
            "revenue_micros": int(data["revenue_micros"]) if data else 0,
            "player_payouts_micros": int(data["player_payouts_micros"]) if data else 0,
        })
        day += timedelta(days=1)
    return trend


async def overview(db: AsyncSession, period: Period, now: datetime) -> dict:
    """Report UTC activity for the active mode and current wallet liabilities."""
    mode = wallet_mode()
    end = now.astimezone(timezone.utc)
    start = period_start(period, end)
    capital = await aggregate(db, {
        "available_micros": func.coalesce(func.sum(Wallet.balance_micros), 0),
        "bonus_available_micros": func.coalesce(func.sum(Wallet.bonus_balance_micros), 0),
        "locked_micros": func.coalesce(func.sum(Wallet.locked_micros), 0),
        "hosted_deposit_micros": func.coalesce(func.sum(Wallet.hosted_deposit_micros), 0),
    })
    capital["demo_wallet_micros"] = capital["available_micros"] + capital["locked_micros"]
    capital["wallet_micros"] = capital["demo_wallet_micros"]

    totals = await aggregate(db, ledger_metrics(), within(LedgerEntry.created_at, start, end), LedgerEntry.mode == mode)
    totals.update(await aggregate(db, {
        "demo_deposits_count": func.count(Deposit.id),
        "demo_deposits_micros": func.coalesce(func.sum(Deposit.amount_micros), 0),
    }, Deposit.mode == "demo", Deposit.status == "completed", within(Deposit.created_at, start, end)))
    totals.update(await settlement_metrics(
        db, Deposit, "deposit.hosted_settlement", "hosted_deposits", start, end,
        Deposit.mode == "live", Deposit.status == "completed",
    ))
    totals.update(await settlement_metrics(
        db, Withdrawal, "withdrawal.approved", "approved_withdrawals", start, end,
        Withdrawal.status == "approved", Withdrawal.mode == mode,
    ))

    pending = Withdrawal.status.in_(["pending", "queued", "submitting", "submitted", "needs_review"])
    withdrawals = await aggregate(db, {
        "withdrawal_requests_count": count_if(within(Withdrawal.created_at, start, end)),
        "pending_withdrawals_count": count_if(pending),
        "pending_withdrawals_micros": sum_if(pending, Withdrawal.amount_micros),
    }, Withdrawal.created_at < end, Withdrawal.mode == mode)
    totals["withdrawal_requests_count"] = withdrawals.pop("withdrawal_requests_count")

    users = await aggregate(db, {
        "users_count": func.count(User.id),
        "new_users_count": count_if(within(User.created_at, start, end)),
    }, User.created_at < end)
    totals["new_users_count"] = users.pop("new_users_count")

    rounds = await aggregate(db, {
        "rounds_count": count_if(within(Round.started_at, start, end)),
        "completed_rounds_count": count_if((Round.state == "complete") & within(Round.ended_at, start, end)),
        "active_rounds_count": count_if(Round.state == "running"),
    }, Round.started_at < end, Round.mode == mode)
    active_rounds_count = rounds.pop("active_rounds_count")
    totals.update(rounds)

    entries = select(
        count_if(Participant.user_id.is_not(None)), count_if(Participant.user_id.is_(None)),
    ).join(Round, Round.id == Participant.round_id).where(
        Participant.is_bot.is_(False), within(Round.started_at, start, end), Round.mode == mode,
    )
    entry_count, archived_entry_count = (await db.execute(entries)).one()
    totals.update(
        entries_count=int(entry_count),
        archived_entries_count=int(archived_entry_count),
        paid_entries_micros=totals["paid_entries_gross_micros"] - totals["paid_entries_refund_micros"],
    )

    trend_start = start or end.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=29)
    return {
        "mode": mode,
        "period": period,
        "period_start": start,
        "period_end": end,
        "capital": capital,
        "totals": totals,
        "active": {**users, **withdrawals, "rounds_count": active_rounds_count},
        "trend": await report_trend(db, trend_start, end, mode),
    }


@router.get("/overview")
async def admin_overview(
    response: Response,
    period: Period = "month",
    _: User = Depends(admin_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return await overview(db, period, datetime.now(timezone.utc))
