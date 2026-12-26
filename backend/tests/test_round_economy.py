from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app import economy, main
from app.database import Base, get_db
from app.models import AppSetting, LedgerEntry, Round, Tier, User, Wallet
from app.security import current_user


@pytest.fixture
def economy_session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as database:
        yield database, AsyncMock(spec=AsyncSession, wraps=database)
    engine.dispose()


def create_player(database, identity, *, role="player", tickets=0, balance=100_000, bonus=0):
    user = User(id=identity, display_name=identity, password_hash="hash", referral_code=identity, role=role)
    wallet = Wallet(
        user_id=user.id, tickets_1=tickets, balance_micros=balance,
        bonus_balance_micros=bonus, hosted_deposit_micros=1_000_000,
    )
    database.add_all([user, wallet])
    return user, wallet


async def test_legacy_paid_and_ticket_bounties_conserve_each_funding_source(economy_session):
    database, db = economy_session
    alice, alice_wallet = create_player(database, "alice", tickets=50, balance=0)
    bob, bob_wallet = create_player(database, "bob", bonus=3_001)
    clara, clara_wallet = create_player(database, "clara")
    database.add_all([
        Tier(cents=1, label_ar="مبتدئ"), Round(id="round", tier_cents=1, state="running", cash_star_rewards=False),
    ])
    database.flush()
    a = await economy.reserve_entry(db, alice, "round", 1, participant_id="a")
    b = await economy.reserve_entry(db, bob, "round", 1, participant_id="b")
    c = await economy.reserve_entry(db, clara, "round", 1, participant_id="c")
    assert (a.entry_source, a.bounty_micros, a.platform_micros) == ("ticket", 5_000, 0)
    assert (b.entry_source, b.bounty_micros, b.platform_micros) == ("cash", 5_000, 5_000)
    assert (a.bonus_bounty_micros, a.bonus_platform_micros) == (5_000, 0)
    assert (b.bonus_bounty_micros, b.bonus_platform_micros) == (1_501, 1_500)
    assert (alice_wallet.balance_micros, alice_wallet.tickets_1) == (0, 49)
    assert (bob_wallet.balance_micros, bob_wallet.bonus_balance_micros, clara_wallet.balance_micros) == (93_001, 0, 90_000)

    drop = await economy.record_star_drop(
        db, "round", a.id, b.id, b.bounty_micros, bonus_dropped_micros=b.bonus_bounty_micros,
    )
    assert drop is not None and drop.bonus_bounty_micros == 1_501
    receipt = await economy.settle_cashout(db, a.id, 3_000, 3, 0, 1, bonus_round_score_micros=1_501)
    assert receipt == await economy.settle_cashout(db, a.id, 3_000, 3, 0, 1, bonus_round_score_micros=1_501)
    assert receipt.payout_micros == 3_000
    assert receipt.bonus_payout_micros == receipt.bonus_balance_micros == alice_wallet.bonus_balance_micros == 1_501
    assert receipt.balance_micros == alice_wallet.balance_micros == 1_499
    assert await economy.settle_round_survivor(db, c.id, 2_000, 2, 0, 0, payout=True) == 2_000
    assert await economy.settle_round_survivor(db, c.id, 2_000, 2, 0, 0, payout=True) == 2_000
    assert clara_wallet.balance_micros == 92_000
    assert alice_wallet.hosted_deposit_micros == 1_000_000
    assert alice_wallet.permanent_score_micros == 3_000
    assert a.bonus_round_score_micros == a.bonus_earnings_micros == 1_501
    assert clara_wallet.permanent_score_micros == 2_000

    assert await economy.settle_round_fund(db, "round") == 10_000
    assert await economy.settle_round_fund(db, "round") == 10_000
    rows = database.scalars(select(LedgerEntry).where(LedgerEntry.round_id == "round")).all()
    assert len([row for row in rows if row.kind == "round_fund"]) == 1
    assert len([row for row in rows if row.kind == "round_winner_payout"]) == 1
    assert len([row for row in rows if row.kind == "round_cashout"]) == 1
    assert {row.idempotency_key: row.bonus_amount_micros for row in rows} == {
        "ticket-bounty:a": -5_000, "entry:b": -3_001, "platform-entry:b": 1_500,
        "entry:c": 0, "platform-entry:c": 0, "round_cashout:a": 1_501,
        "round_winner_payout:c": 0, "round-fund:round": 5_000,
    }
    assert all(row.amount_micros != 0 for row in rows)
    assert sum(row.amount_micros - row.bonus_amount_micros for row in rows) == 0
    assert sum(row.bonus_amount_micros for row in rows) == 0


async def test_legacy_ticket_prizes_stay_promotional(economy_session):
    database, db = economy_session
    user, wallet = create_player(database, "player", tickets=1, balance=0)
    opponent, _ = create_player(database, "opponent", tickets=1, balance=0)
    database.add_all([
        Tier(cents=1, label_ar="مبتدئ"), Round(id="round", tier_cents=1, state="running", cash_star_rewards=False),
    ])
    database.flush()
    participant = await economy.reserve_entry(db, user, "round", 1, participant_id="p")
    other = await economy.reserve_entry(db, opponent, "round", 1, participant_id="o")
    await economy.record_star_drop(db, "round", participant.id, other.id, 5_000, bonus_dropped_micros=5_000)

    with pytest.raises(RuntimeError, match="Invalid bounty payout"):
        await economy.settle_cashout(db, participant.id, 2_500, 4, 0, 1)
    assert participant.state == "alive"
    await economy.settle_round_survivor(db, participant.id, 2_500, 4, 0, 1, payout=True, bonus_round_score_micros=2_500)
    assert wallet.balance_micros == 0 and wallet.bonus_balance_micros == 2_500
    assert await economy.settle_round_fund(db, "round") == 7_500
    rows = database.scalars(select(LedgerEntry).where(LedgerEntry.round_id == "round")).all()
    assert all(row.amount_micros == row.bonus_amount_micros for row in rows)

    wallet.bonus_balance_micros = 10_000_000
    with pytest.raises(HTTPException) as unavailable:
        await economy.create_withdrawal(db, user, 500, "coinpayments")
    assert unavailable.value.status_code == 409
    assert wallet.bonus_balance_micros == 10_000_000 and wallet.locked_micros == 0


async def test_new_ticket_round_sponsors_real_prizes_without_creating_revenue(economy_session):
    database, db = economy_session
    player, wallet = create_player(database, "player", tickets=1, balance=0)
    opponent, _ = create_player(database, "other", tickets=1, balance=0)
    round_row = Round(id="cash-stars", tier_cents=1, state="running")
    database.add_all([Tier(cents=1, label_ar="مبتدئ"), round_row])
    database.flush()
    assert round_row.cash_star_rewards

    participant = await economy.reserve_entry(db, player, round_row.id, 1, participant_id="p")
    other = await economy.reserve_entry(db, opponent, round_row.id, 1, participant_id="o")
    assert participant.bonus_bounty_micros == other.bonus_bounty_micros == 5_000
    with pytest.raises(RuntimeError, match="Invalid bounty drop"):
        await economy.record_star_drop(db, round_row.id, participant.id, other.id, 5_000, bonus_dropped_micros=5_000)
    assert await economy.record_star_drop(db, round_row.id, participant.id, other.id, 5_000)
    with pytest.raises(RuntimeError, match="Invalid bounty payout"):
        await economy.settle_cashout(db, participant.id, 2_500, 4, 0, 1, bonus_round_score_micros=2_500)

    payout = await economy.settle_cashout(db, participant.id, 2_500, 4, 0, 1)
    assert payout == await economy.settle_cashout(db, participant.id, 2_500, 4, 0, 1)
    assert payout.payout_micros == wallet.balance_micros == 2_500
    assert payout.bonus_payout_micros == wallet.bonus_balance_micros == 0
    assert await economy.settle_round_fund(db, round_row.id) == 7_500
    assert await economy.settle_round_fund(db, round_row.id) == 7_500
    entries = database.scalars(select(LedgerEntry).where(LedgerEntry.round_id == round_row.id)).all()
    assert {row.idempotency_key: row.amount_micros for row in entries} == {
        "ticket-bounty:p": -5_000, "ticket-bounty:o": -5_000,
        "round_cashout:p": 2_500, "round-fund:cash-stars": 7_500,
    }
    assert all(row.bonus_amount_micros == 0 for row in entries)
    assert sum(row.amount_micros for row in entries if row.user_id is None) == -2_500


async def test_new_mixed_round_cash_sponsorship_conserves_real_funds(economy_session):
    database, db = economy_session
    paid, paid_wallet = create_player(database, "paid", balance=10_000)
    mixed, mixed_wallet = create_player(database, "mixed", balance=7_000, bonus=3_001)
    promo, promo_wallet = create_player(database, "promo", balance=0, bonus=10_000)
    free, free_wallet = create_player(database, "free", balance=0, tickets=1)
    round_row = Round(id="mixed-stars", tier_cents=1, state="running", cash_star_rewards=True)
    database.add_all([Tier(cents=1, label_ar="مبتدئ"), round_row])
    database.flush()
    for player in (paid, mixed, promo, free):
        await economy.reserve_entry(db, player, round_row.id, 1, participant_id=player.id)

    assert (paid_wallet.balance_micros, mixed_wallet.balance_micros, mixed_wallet.bonus_balance_micros) == (0, 1, 0)
    assert (promo_wallet.balance_micros, promo_wallet.bonus_balance_micros, free_wallet.tickets_1) == (0, 0, 0)
    await economy.record_star_drop(db, round_row.id, free.id, promo.id, 5_000)
    await economy.record_star_drop(db, round_row.id, mixed.id, paid.id, 5_000)
    assert (await economy.settle_cashout(db, free.id, 4_000, 6, 0, 1)).bonus_payout_micros == 0
    assert await economy.settle_round_survivor(db, mixed.id, 2_500, 4, 0, 1, payout=True) == 2_500
    assert (free_wallet.balance_micros, mixed_wallet.balance_micros) == (4_000, 2_501)
    assert await economy.settle_round_fund(db, round_row.id) == 13_500

    entries = {row.idempotency_key: row for row in database.scalars(
        select(LedgerEntry).where(LedgerEntry.round_id == round_row.id),
    ).all()}
    assert entries["cash-star-sponsor:mixed"].amount_micros == -1_501
    assert entries["cash-star-sponsor:promo"].amount_micros == -5_000
    assert entries["cash-star-retire:mixed"].bonus_amount_micros == 1_501
    assert entries["cash-star-retire:promo"].bonus_amount_micros == 5_000
    assert entries["round-fund:mixed-stars"].bonus_amount_micros == 0
    assert sum(row.bonus_amount_micros for row in entries.values()) == 0
    assert sum(row.amount_micros - row.bonus_amount_micros for row in entries.values()) == 0
    assert sum(row.amount_micros - row.bonus_amount_micros for row in entries.values() if row.user_id is None) == 10_499


async def test_store_spends_promotional_credit_before_real_balance(economy_session):
    database, db = economy_session
    user, wallet = create_player(database, "player", balance=100_000, bonus=75_000)
    database.flush()
    purchase = await economy.purchase_store_item(db, user, "premium_spin", 1)

    assert (wallet.balance_micros, wallet.bonus_balance_micros, wallet.premium_spins) == (75_000, 0, 1)
    debit = database.scalar(select(LedgerEntry).where(LedgerEntry.idempotency_key == f"store:{purchase.id}"))
    assert (debit.amount_micros, debit.bonus_amount_micros) == (-100_000, -75_000)


async def test_non_cash_roulette_rewards_grant_items_without_zero_ledger_rows(economy_session, monkeypatch):
    database, db = economy_session
    user, wallet = create_player(database, "player")
    database.flush()
    tickets_before = wallet.tickets_1
    balance_before = wallet.balance_micros
    monkeypatch.setattr(economy.random, "choices", lambda *args, **kwargs: [("ticket_1", 1, 1)])
    reward = await economy.spin_roulette(db, user)
    assert reward.reward_type == "ticket_1"
    assert wallet.tickets_1 == tickets_before + 1
    assert wallet.balance_micros == balance_before
    assert not database.scalars(select(LedgerEntry)).all()

    monkeypatch.setattr(economy.random, "choices", lambda *args, **kwargs: [("cash", 1, 1)])
    await economy.spin_roulette(db, user)
    rows = database.scalars(select(LedgerEntry)).all()
    assert len(rows) == 1 and rows[0].amount_micros == rows[0].bonus_amount_micros == 10_000
    assert wallet.balance_micros == balance_before and wallet.bonus_balance_micros == 10_000


async def test_wallet_history_excludes_old_zero_rows_and_keeps_fractional_cents(economy_session):
    database, db = economy_session
    user, _ = create_player(database, "player")
    database.add_all([
        LedgerEntry(user_id=user.id, kind="round_entry", amount_micros=0, idempotency_key="free-entry"),
        LedgerEntry(user_id=user.id, kind="round_cashout", amount_micros=5_000, idempotency_key="cashout"),
        LedgerEntry(user_id=user.id, kind="round_entry", amount_micros=-5_000, idempotency_key="entry"),
    ])
    database.flush()
    result = await main.wallet_history(user, db)
    assert {row["amount_micros"] for row in result["entries"]} == {5_000, -5_000}


async def test_timeout_forfeits_all_star_value_to_fund(economy_session):
    database, db = economy_session
    user, wallet = create_player(database, "player")
    database.add_all([Tier(cents=1, label_ar="مبتدئ"), Round(id="round", tier_cents=1, state="running")])
    database.flush()
    participant = await economy.reserve_entry(db, user, "round", 1, participant_id="p")
    with pytest.raises(RuntimeError, match="Invalid bounty payout"):
        await economy.settle_cashout(db, participant.id, 5_001, 1, 0, 0)
    assert participant.state == "alive"
    assert await economy.settle_round_survivor(db, participant.id, 3_000, 3, 1, 0, payout=False) == 0
    assert participant.state == "timed_out"
    assert participant.round_score_micros == wallet.permanent_score_micros == 0
    assert wallet.balance_micros == 90_000
    assert wallet.snk_coin_micros == 30_000
    assert await economy.settle_round_fund(db, "round") == 5_000


async def test_higher_tier_requires_confirmed_demo_deposit(economy_session):
    database, db = economy_session
    user, wallet = create_player(database, "player")
    database.add_all([Tier(cents=10, label_ar="عادي"), Round(id="round", tier_cents=10, state="running")])
    database.flush()
    with pytest.raises(HTTPException) as unfunded:
        await economy.reserve_entry(db, user, "round", 10)
    assert unfunded.value.status_code == 403
    assert not user.has_funded
    assert wallet.hosted_deposit_micros == 1_000_000
    assert (await economy.demo_deposit(db, user, 1_000, "coinpayments")).status == "completed"
    assert user.has_funded
    assert (await economy.reserve_entry(db, user, "round", 10)).entry_source == "cash"


async def test_admin_can_change_matchmaking_minimum_without_resetting_core_settings(economy_session):
    database, db = economy_session
    user, _ = create_player(database, "player")
    admin, _ = create_player(database, "operator", role="admin")
    database.add(AppSetting(key="core", value={"round_duration_seconds": 180, "min_deposit_cents": 2_000}))
    database.commit()
    path = "/api/admin/config/matchmaking"
    current_account = user
    legacy_input = {
        "round_duration_seconds": 240, "min_deposit_cents": 2_000, "min_withdrawal_cents": 500,
        "withdrawal_fee_bps": 0, "shamcash_enabled": False, "coinpayments_enabled": True, "agent_enabled": True,
    }

    async def account():
        return current_account

    async def session():
        yield db

    main.app.dependency_overrides.update({current_user: account, get_db: session})
    try:
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            assert (await client.patch(path, json={"min_round_players": 6})).status_code == 403
            current_account = admin
            assert (await client.get(path)).json() == {"min_round_players": 5, "bot_fill_enabled": False}
            for value in (1, 31, 5.5, True, "6"):
                assert (await client.patch(path, json={"min_round_players": value})).status_code == 422
            assert (await client.patch(path, json={"min_round_players": 6})).json() == {"min_round_players": 6, "bot_fill_enabled": False}
            for value in (1, "true", "false"):
                assert (await client.patch(path, json={"min_round_players": 6, "bot_fill_enabled": value})).status_code == 422
            enabled = await client.patch(path, json={"min_round_players": 6, "bot_fill_enabled": True})
            assert enabled.json() == {"min_round_players": 6, "bot_fill_enabled": True}
            assert (await client.patch(path, json={"min_round_players": 7})).json() == {"min_round_players": 7, "bot_fill_enabled": True}
            assert database.get(AppSetting, "core").value["round_duration_seconds"] == 180
            legacy = await client.put("/api/admin/config", json=legacy_input)
            assert legacy.status_code == 200 and legacy.json()["min_round_players"] == 7
            assert legacy.json()["bot_fill_enabled"] is True
            assert (await client.get("/api/lobby")).json()["min_round_players"] == 7
    finally:
        del main.app.dependency_overrides[current_user]
        del main.app.dependency_overrides[get_db]
