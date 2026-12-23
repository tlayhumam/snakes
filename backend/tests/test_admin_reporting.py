from datetime import datetime, timezone
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.admin_reporting import overview, router
from app.database import Base, get_db
from app.models import AuditEvent, Deposit, LedgerEntry, Participant, Round, User, Wallet, Withdrawal
from app.security import current_user


NOW = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)
WEEK = datetime(2026, 12, 14, tzinfo=timezone.utc)
MONTH = datetime(2026, 12, 1, tzinfo=timezone.utc)
NOVEMBER = datetime(2026, 11, 30, 23, 59, tzinfo=timezone.utc)
FUTURE = datetime(2026, 12, 16, 18, tzinfo=timezone.utc)


@pytest.fixture
def reporting_db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session, AsyncMock(spec=AsyncSession, wraps=session)
    engine.dispose()


def ledger(key, kind, amount, at=WEEK, user_id=None, **fields):
    return LedgerEntry(idempotency_key=key, kind=kind, amount_micros=amount, user_id=user_id, created_at=at, **fields)


async def test_dates_and_funds_are_reconciled_without_combining_with_hosted_funds(reporting_db):
    database, db = reporting_db
    database.add_all([
        User(id="player", display_name="Test player", password_hash="hash", referral_code="PLAYER", created_at=NOVEMBER),
        User(id="operator", display_name="Admin", password_hash="hash", referral_code="ADMIN", role="admin", created_at=WEEK),
        Wallet(user_id="player", balance_micros=12_505, locked_micros=22_011, hosted_deposit_micros=140_020_000),
        Wallet(user_id="operator", balance_micros=25_000, locked_micros=0, hosted_deposit_micros=0),
        ledger("entry", "platform_entry_share", 5_000),
        ledger("round-fund", "round_fund", 2_500),
        ledger("ticket", "demo_ticket_bounty_funding", -5_000),
        ledger("shop", "arena_power_purchase", -50_000, user_id="player"),
        ledger("roulette", "roulette_reward", 10_000, user_id="player"),
        ledger("winner", "round_winner_payout", 1_071, user_id="player"),
        ledger("manual-credit", "admin_wallet_adjustment", 50_010_000, user_id="player"),
        ledger("manual-debit", "admin_wallet_adjustment", -12_080_000, user_id="player"),
        ledger("entry:ongoing", "round_entry", -10_000, user_id="player", round_id="ongoing"),
        ledger("entry:complete", "round_entry", -10_000, MONTH, user_id="player", round_id="complete"),
        ledger("entry:future", "round_entry", -10_000, FUTURE, user_id="player", round_id="future"),
        ledger("old", "platform_entry_share", 25_001, NOVEMBER),
        ledger("earlier", "platform_entry_share", 100_010, MONTH),
        ledger("future", "platform_entry_share", 234_000_000, FUTURE),
        Deposit(id="demo", user_id="player", amount_micros=90_010_000, method="agent", status="completed", mode="demo", created_at=WEEK),
        Deposit(id="live", user_id="player", amount_micros=140_020_000, method="coinpayments", status="completed", mode="live", created_at=NOVEMBER),
        Deposit(id="live-old", user_id="player", amount_micros=50_000_000, method="coinpayments", status="completed", mode="live", created_at=NOVEMBER),
        Deposit(id="future-deposit", user_id="player", amount_micros=1_000_000, method="agent", status="completed", mode="demo", created_at=FUTURE),
        Withdrawal(id="approved", user_id="player", amount_micros=54_000_000, method="agent", status="approved", created_at=NOVEMBER),
        Withdrawal(id="pending", user_id="player", amount_micros=22_011, method="agent", status="pending", created_at=WEEK),
        AuditEvent(action="deposit.hosted_settlement", target_type="deposit", target_id="live", created_at=WEEK),
        AuditEvent(action="deposit.hosted_settlement", target_type="deposit", target_id="live", created_at=WEEK),
        AuditEvent(action="deposit.hosted_settlement", target_type="deposit", target_id="live-old", created_at=NOVEMBER),
        AuditEvent(action="deposit.hosted_settlement", target_type="deposit", target_id="live-old", created_at=WEEK),
        AuditEvent(action="withdrawal.approved", target_type="withdrawal", target_id="approved", created_at=WEEK),
        Round(id="ongoing", tier_cents=1, state="running", started_at=WEEK),
        Round(id="complete", tier_cents=1, state="complete", started_at=MONTH, ended_at=WEEK),
        Round(id="future", tier_cents=1, state="running", started_at=FUTURE),
        Participant(round_id="ongoing", user_id="player", display_name="Test player", entry_source="cash", bounty_micros=5_000, platform_micros=5_000),
        Participant(round_id="ongoing", user_id="operator", display_name="Admin", entry_source="ticket", bounty_micros=5_000, platform_micros=0),
        Participant(round_id="ongoing", display_name="Bot", is_bot=True, entry_source="cash", bounty_micros=5_000, platform_micros=5_000),
        Participant(round_id="complete", user_id="player", display_name="Test player", entry_source="cash", bounty_micros=5_000, platform_micros=5_000),
        Participant(round_id="future", user_id="player", display_name="Test player", entry_source="cash", bounty_micros=5_000, platform_micros=5_000),
    ])
    database.commit()

    weekly = await overview(db, "week", NOW)
    monthly = await overview(db, "month", NOW)
    lifetime = await overview(db, "all", NOW)

    assert [weekly["period_start"], monthly["period_start"], lifetime["period_start"]] == [WEEK, MONTH, None]
    assert weekly["period_end"] == NOW
    assert weekly["capital"] == monthly["capital"] == lifetime["capital"] == {
        "available_micros": 37_505, "bonus_available_micros": 0, "locked_micros": 22_011,
        "demo_wallet_micros": 59_516, "wallet_micros": 59_516, "hosted_deposit_micros": 140_020_000,
    }
    assert weekly["active"] == {
        "users_count": 2, "rounds_count": 1,
        "pending_withdrawals_count": 1, "pending_withdrawals_micros": 22_011,
    }
    assert weekly["totals"] == {
        "revenue_micros": 42_500, "entry_share_micros": 5_000, "game_fund_micros": 2_500, "shop_revenue_micros": 50_000,
        "withdrawal_fees_micros": 0, "round_void_adjustment_micros": 0, "other_revenue_adjustment_micros": 0,
        "archived_entries_count": 0, "archived_entry_share_micros": 0, "archived_ticket_funding_micros": 0,
        "promo_cost_micros": 15_000, "player_payouts_micros": 1_071, "manual_credits_micros": 50_010_000,
        "manual_debits_micros": 12_080_000, "demo_deposits_count": 1, "demo_deposits_micros": 90_010_000,
        "hosted_deposits_count": 1, "hosted_deposits_micros": 140_020_000,
        "approved_withdrawals_count": 1, "approved_withdrawals_micros": 54_000_000, "withdrawal_requests_count": 1,
        "new_users_count": 1, "rounds_count": 1, "completed_rounds_count": 1, "entries_count": 2,
        "paid_entries_count": 1, "paid_entries_micros": 10_000, "paid_entries_gross_micros": 10_000,
        "paid_entries_refund_count": 0, "paid_entries_refund_micros": 0,
        "promo_face_value_cost_micros": 0, "promo_manual_credits_micros": 0, "promo_manual_debits_micros": 0,
        "promo_player_payouts_micros": 0, "promo_entries_micros": 0, "promo_game_fund_micros": 0,
        "promo_archived_ticket_funding_micros": 0,
    }
    assert monthly["totals"]["paid_entries_micros"] == 20_000
    assert lifetime["totals"]["hosted_deposits_micros"] == 190_020_000
    assert lifetime["totals"]["revenue_micros"] == 167_511
    assert monthly["totals"]["revenue_micros"] == 142_510
    assert weekly["trend"] == [
        {"date": "2026-12-14", "revenue_micros": 42_500, "player_payouts_micros": 1_071},
        {"date": "2026-12-15", "revenue_micros": 0, "player_payouts_micros": 0},
        {"date": "2026-12-16", "revenue_micros": 0, "player_payouts_micros": 0},
    ]
    assert len(lifetime["trend"]) == 30


async def test_retained_detached_seats_keep_platform_settlements_separate_from_wallet_activity(reporting_db):
    database, db = reporting_db
    database.add_all([
        User(id="player", display_name="Test player", password_hash="hash", referral_code="PLAYER"),
        Round(id="mixed", tier_cents=50, state="complete", started_at=WEEK, ended_at=WEEK),
        Participant(
            id="linked", round_id="mixed", user_id="player", display_name="Test player",
            entry_source="cash", platform_micros=250_000, bounty_micros=250_000,
        ),
        Participant(
            id="detached-paid", round_id="mixed", display_name="Archived",
            entry_source="cash", platform_micros=250_000, bounty_micros=250_000, earnings_micros=100_000,
        ),
        Participant(
            id="detached-ticket", round_id="mixed", display_name="Archived",
            entry_source="ticket", platform_micros=0, bounty_micros=250_000,
        ),
        Participant(
            id="bot", round_id="mixed", display_name="Bot", is_bot=True,
            entry_source="ticket", platform_micros=0, bounty_micros=250_000,
        ),
        ledger("entry:linked", "round_entry", -500_000, user_id="player", round_id="mixed"),
        ledger("platform-entry:linked", "platform_entry_share", 250_000, round_id="mixed"),
        ledger("platform-entry:detached-paid", "platform_entry_share", 250_000, round_id="mixed"),
        ledger("ticket-bounty:detached-ticket", "demo_ticket_bounty_funding", -250_000, round_id="mixed"),
        ledger("ticket-bounty:bot", "demo_ticket_bounty_funding", -250_000, round_id="mixed"),
        ledger("round-fund:mixed", "round_fund", 600_000, round_id="mixed"),
        ledger("round_winner_payout:linked", "round_winner_payout", 50_000, user_id="player", round_id="mixed"),
    ])
    database.commit()

    totals = (await overview(db, "week", NOW))["totals"]

    assert totals["entries_count"] == 1
    assert totals["archived_entries_count"] == 2
    assert totals["paid_entries_count"] == 1
    assert totals["paid_entries_micros"] == 500_000
    assert totals["player_payouts_micros"] == 50_000
    assert totals["entry_share_micros"] == 500_000
    assert totals["archived_entry_share_micros"] == 250_000
    assert totals["promo_cost_micros"] == 500_000
    assert totals["archived_ticket_funding_micros"] == 250_000
    assert totals["game_fund_micros"] == 600_000
    assert totals["revenue_micros"] == 600_000


@pytest.mark.parametrize(("entry_bonus", "power_bonus"), [(0, 0), (300_001, 20_000), (1_000_000, 50_000)])
async def test_void_refunds_reduce_the_correct_revenue_and_entry_totals_on_refund_date(reporting_db, entry_bonus, power_bonus):
    database, db = reporting_db
    bonus_share = entry_bonus // 2
    cash_share = 500_000 - bonus_share
    cash_entry = 1_000_000 - entry_bonus
    cash_power = 50_000 - power_bonus
    database.add_all([
        User(id="player", display_name="Test player", password_hash="hash", referral_code="PLAYER"),
        Round(id="void", tier_cents=100, state="voided", started_at=NOVEMBER, ended_at=WEEK),
        ledger("entry:charged", "round_entry", -1_000_000, NOVEMBER, "player",
               id="entry", round_id="void", bonus_amount_micros=-entry_bonus),
        ledger("platform-entry:charged", "platform_entry_share", 500_000, NOVEMBER,
               round_id="void", bonus_amount_micros=bonus_share),
        ledger("power:charged", "arena_power_purchase", -50_000, NOVEMBER, "player",
               id="power", round_id="void", bonus_amount_micros=-power_bonus),
        ledger("void-refund:entry", "round_void_refund", 1_000_000, user_id="player",
               round_id="void", bonus_amount_micros=entry_bonus),
        ledger("void-refund:power", "round_void_refund", 50_000, user_id="player",
               round_id="void", bonus_amount_micros=power_bonus),
        ledger("void-refund:unmatched", "round_void_refund", 1_000, user_id="player", round_id="void"),
        ledger("void-fund:void", "round_void_reconciliation", -cash_share, round_id="void"),
        ledger("void-bonus-fund:void", "round_void_reconciliation", -bonus_share,
               round_id="void", bonus_amount_micros=-bonus_share),
        ledger("withdrawal-fee:paid", "withdrawal_fee", 5_000),
        ledger("other:adjustment", "other_platform_reconciliation", 30_000),
    ])
    database.commit()

    report = await overview(db, "week", NOW)
    weekly = report["totals"]
    lifetime = (await overview(db, "all", NOW))["totals"]

    assert weekly["paid_entries_count"] == 0
    assert weekly["paid_entries_refund_count"] == int(cash_entry > 0)
    assert weekly["paid_entries_gross_micros"] == 0
    assert weekly["paid_entries_refund_micros"] == cash_entry
    assert weekly["paid_entries_micros"] == -cash_entry
    assert weekly["promo_entries_micros"] == -entry_bonus
    assert weekly["shop_revenue_micros"] == -cash_power
    assert weekly["round_void_adjustment_micros"] == -cash_share
    assert weekly["other_revenue_adjustment_micros"] == 30_000
    assert weekly["revenue_micros"] == 5_000 + 30_000 - cash_share - cash_power
    assert report["trend"][0]["revenue_micros"] == weekly["revenue_micros"]
    assert weekly["revenue_micros"] == (
        weekly["entry_share_micros"] + weekly["game_fund_micros"] + weekly["shop_revenue_micros"]
        + weekly["withdrawal_fees_micros"] - weekly["promo_cost_micros"] + weekly["round_void_adjustment_micros"]
        + weekly["other_revenue_adjustment_micros"]
    )
    assert lifetime["paid_entries_count"] == lifetime["paid_entries_refund_count"] == int(cash_entry > 0)
    assert lifetime["paid_entries_micros"] == lifetime["promo_entries_micros"] == lifetime["shop_revenue_micros"] == 0
    assert lifetime["revenue_micros"] == 35_000


async def test_promotional_ledger_movements_stay_out_of_cash_reporting(reporting_db):
    database, db = reporting_db
    database.add_all([
        User(id="player", display_name="Test player", password_hash="hash", referral_code="PLAYER"),
        Wallet(user_id="player", balance_micros=100_000, locked_micros=500, bonus_balance_micros=250_000),
        Round(id="promo-round", tier_cents=1, state="complete", started_at=WEEK, ended_at=WEEK),
        Participant(
            id="promo-archived", round_id="promo-round", display_name="Archived",
            entry_source="ticket", bounty_micros=5_000, bonus_bounty_micros=5_000, platform_micros=0,
        ),
        ledger("entry:mixed", "round_entry", -10_000, user_id="player", bonus_amount_micros=-3_001),
        ledger("entry:bonus", "round_entry", -10_000, user_id="player", bonus_amount_micros=-10_000),
        ledger("entry-share", "platform_entry_share", 5_000, bonus_amount_micros=1_500),
        ledger("ticket-bounty:promo-archived", "demo_ticket_bounty_funding", -5_000, bonus_amount_micros=-5_000, round_id="promo-round"),
        ledger("game-fund", "round_fund", 3_500, bonus_amount_micros=1_500),
        ledger("power", "arena_power_purchase", -50_000, user_id="player", bonus_amount_micros=-41_000),
        ledger("store", "store_purchase", -100_000, user_id="player", bonus_amount_micros=-100_000),
        ledger("round-payout", "round_cashout", 175_000, user_id="player", bonus_amount_micros=75_000),
        ledger("roulette", "roulette_reward", 50_000, user_id="player", bonus_amount_micros=50_000),
        ledger("manual-credit", "admin_wallet_adjustment", 15_000_000, user_id="player", bonus_amount_micros=15_000_000),
        ledger("manual-debit", "admin_wallet_adjustment", -1_000, user_id="player", bonus_amount_micros=-500),
        ledger("void-only-bonus", "round_void_reconciliation", 1_250, bonus_amount_micros=1_250),
    ])
    database.commit()

    report = await overview(db, "week", NOW)
    totals = report["totals"]
    assert report["capital"]["wallet_micros"] == 100_500
    assert report["capital"]["bonus_available_micros"] == 250_000
    assert totals["revenue_micros"] == 14_500
    assert totals["entry_share_micros"] == 3_500
    assert totals["game_fund_micros"] == 2_000
    assert totals["shop_revenue_micros"] == 9_000
    assert totals["promo_cost_micros"] == totals["manual_credits_micros"] == totals["round_void_adjustment_micros"] == 0
    assert totals["manual_debits_micros"] == 500
    assert totals["player_payouts_micros"] == 100_000
    assert totals["paid_entries_count"] == 1
    assert totals["paid_entries_micros"] == 6_999
    assert totals["promo_entries_micros"] == 13_001
    assert totals["promo_game_fund_micros"] == 1_500
    assert totals["promo_face_value_cost_micros"] == 55_000
    assert totals["archived_ticket_funding_micros"] == 0
    assert totals["promo_archived_ticket_funding_micros"] == 5_000
    assert totals["promo_manual_credits_micros"] == 15_000_000
    assert totals["promo_manual_debits_micros"] == 500
    assert totals["promo_player_payouts_micros"] == 75_000
    assert report["trend"][0]["revenue_micros"] == 14_500


@pytest.mark.parametrize("payout", [0, 2_500])
async def test_promotional_entry_and_ticket_cash_sponsorship_offset_the_round_fund(reporting_db, payout):
    database, db = reporting_db
    database.add_all([
        User(id="player", display_name="Test player", password_hash="hash", referral_code="PLAYER"),
        ledger("entry:bonus", "round_entry", -10_000, user_id="player", bonus_amount_micros=-10_000),
        ledger("platform-entry:bonus", "platform_entry_share", 5_000, bonus_amount_micros=5_000),
        ledger("cash-star-sponsor:bonus", "cash_star_promo_funding", -5_000),
        ledger("cash-star-retire:bonus", "cash_star_bonus_retirement", 5_000, bonus_amount_micros=5_000),
        ledger("ticket-bounty:ticket", "demo_ticket_bounty_funding", -5_000),
        ledger("round-fund", "round_fund", 10_000 - payout),
        ledger("round-payout", "round_cashout", payout, user_id="player"),
    ])
    database.commit()

    totals = (await overview(db, "week", NOW))["totals"]
    assert totals["promo_cost_micros"] == 10_000
    assert totals["game_fund_micros"] == 10_000 - payout
    assert totals["revenue_micros"] == -payout
    assert totals["player_payouts_micros"] == payout
    assert totals["promo_entries_micros"] == 10_000
    assert totals["paid_entries_micros"] == totals["promo_game_fund_micros"] == totals["promo_player_payouts_micros"] == 0


async def test_overview_requires_admin_and_empty_reporting_returns_zero(reporting_db):
    _, db = reporting_db
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = lambda: db
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://test") as client:
        assert (await client.get("/api/admin/overview")).status_code == 401
        app.dependency_overrides[current_user] = lambda: User(role="player")
        assert (await client.get("/api/admin/overview")).status_code == 403
        app.dependency_overrides[current_user] = lambda: User(role="admin")
        assert (await client.get("/api/admin/overview?period=forever")).status_code == 422
        response = await client.get("/api/admin/overview?period=all")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        data = response.json()
        assert all(value == 0 for value in data["capital"].values())
        assert all(value == 0 for value in data["totals"].values())
        assert all(value == 0 for value in data["active"].values())
        assert len(data["trend"]) == 30
