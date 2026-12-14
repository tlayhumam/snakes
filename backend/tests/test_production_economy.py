from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app import economy
from app.database import Base
from app.models import AppSetting, LedgerEntry, ReferralReward, Round, Tier, User, Wallet, Withdrawal
from app.schemas import WithdrawalDecision, WithdrawalInput


@pytest.fixture
def live_economy(monkeypatch):
    monkeypatch.setattr(economy, "get_settings", lambda: SimpleNamespace(live_payments_enabled=True))
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as database:
        user = User(id="player", display_name="Player", password_hash="hash", referral_code="PLAYER")
        wallet = Wallet(user_id=user.id, balance_micros=20_000_000, tickets_1=0)
        database.add_all([user, wallet])
        database.flush()
        yield database, AsyncMock(spec=AsyncSession, wraps=database), user, wallet
    engine.dispose()


async def test_live_withdrawal_reserves_once_and_rejects_reused_parameters(live_economy):
    database, db, user, wallet = live_economy
    database.add(AppSetting(key="core", value={"min_withdrawal_cents": 700, "withdrawal_fee_bps": 250}))
    key = str(uuid4())
    withdrawal = await economy.create_withdrawal(db, user, 750, "coinpayments", destination="network:wallet-address", request_key=key)
    assert withdrawal.mode == "live"
    assert withdrawal.destination == "network:wallet-address"
    assert withdrawal.amount_micros == 7_500_000
    assert withdrawal.fee_micros == 187_500
    assert (wallet.balance_micros, wallet.locked_micros) == (12_500_000, 7_500_000)
    assert await economy.create_withdrawal(db, user, 750, "coinpayments", destination="network:wallet-address", request_key=key) is withdrawal
    assert (wallet.balance_micros, wallet.locked_micros) == (12_500_000, 7_500_000)
    for changed in ({"amount_cents": 800}, {"destination": "different-wallet"}, {"method": "agent"}):
        request = {"amount_cents": 750, "method": "coinpayments", "destination": "network:wallet-address", "request_key": key, **changed}
        with pytest.raises(HTTPException) as error:
            await economy.create_withdrawal(db, user, **request)
        assert error.value.status_code == 409
    rows = database.scalars(select(LedgerEntry)).all()
    assert len(rows) == 1 and rows[0].mode == "live"
    assert rows[0].amount_micros == -7_500_000
    assert database.scalars(select(Withdrawal)).all() == [withdrawal]


async def test_live_withdrawal_validates_destination_limit_method_and_balance(live_economy):
    database, db, user, wallet = live_economy
    database.add(AppSetting(key="core", value={"min_withdrawal_cents": 700, "agent_enabled": False}))
    good = {"amount_cents": 750, "method": "coinpayments", "destination": "wallet-address", "request_key": str(uuid4())}
    for changed in (
        {"destination": None}, {"destination": "  "}, {"destination": "x" * 251},
        {"destination": "wallet\naddress"}, {"request_key": None}, {"request_key": "invalid"},
        {"amount_cents": 600}, {"method": "agent"}, {"amount_cents": 3_000},
    ):
        with pytest.raises(HTTPException):
            await economy.create_withdrawal(db, user, **{**good, **changed})
    assert wallet.balance_micros == 20_000_000 and wallet.locked_micros == 0
    assert not database.scalars(select(Withdrawal)).all()
    assert not database.scalars(select(LedgerEntry)).all()


async def test_confirmed_funding_activates_referral_rewards_only_once(live_economy):
    database, db, user, _ = live_economy
    referrer = User(id="referrer", display_name="Referrer", password_hash="hash", referral_code="REF")
    referrer_wallet = Wallet(user_id="referrer", tickets_10=0, spins=0)
    database.add_all([referrer, referrer_wallet])
    user.referred_by_id = referrer.id
    database.flush()
    assert not await economy.activate_funded_account(db, user, 9_999_999)
    assert not user.has_funded
    assert await economy.activate_funded_account(db, user, 10_000_000)
    assert user.has_funded and user.referral_activated_at
    assert (referrer_wallet.tickets_10, referrer_wallet.spins) == (5, 5)
    assert not await economy.activate_funded_account(db, user, 10_000_000)
    assert (referrer_wallet.tickets_10, referrer_wallet.spins) == (5, 5)
    reward = database.scalars(select(ReferralReward)).all()
    assert len(reward) == 1 and reward[0].milestone_key == "activation:player"


async def test_production_ticket_funding_is_recorded_in_live_mode(live_economy):
    database, db, user, wallet = live_economy
    wallet.balance_micros = 0
    wallet.tickets_1 = 1
    database.add_all([Tier(cents=1, label_ar="مبتدئ"), Round(id="round", tier_cents=1, mode="live", state="running")])
    database.flush()
    participant = await economy.reserve_entry(db, user, "round", 1, participant_id="p")
    assert participant.entry_source == "ticket"
    assert participant.platform_micros == 0 and participant.bounty_micros == 5_000
    assert await economy.settle_round_fund(db, "round") == 5_000
    ledger = database.scalars(select(LedgerEntry)).all()
    assert all(row.mode == "live" for row in ledger)
    assert {row.kind for row in ledger} == {"round_entry", "ticket_bounty_funding", "round_fund"}
    assert sum(row.amount_micros for row in ledger) == 0
    with pytest.raises(HTTPException):
        await economy.award_bot_kill(db, user.id, "round", 1, "bot")
    assert wallet.balance_micros == 0


def test_withdrawal_schema_validates_reference_and_key():
    key = str(uuid4())
    payload = WithdrawalInput(amount_cents=500, method="coinpayments", destination="  wallet-address  ", idempotency_key=key)
    assert payload.destination == "wallet-address" and str(payload.idempotency_key) == key
    for changed in ({"amount_cents": True}, {"idempotency_key": "not-a-uuid"}, {"destination": "bad\naddress"}):
        with pytest.raises(ValidationError):
            WithdrawalInput(**{**payload.model_dump(), **changed})
    assert WithdrawalDecision(decision="approved", payout_reference="  tx-reference  ").payout_reference == "tx-reference"


async def test_live_admin_activity_uses_persisted_modes_and_hides_deposit_mirror(live_economy, monkeypatch):
    from app import admin_activity, admin_reporting
    from app.models import Deposit
    from datetime import datetime, timezone

    database, db, user, _ = live_economy
    monkeypatch.setattr(admin_activity, "wallet_mode", lambda: "live")
    monkeypatch.setattr(admin_reporting, "wallet_mode", lambda: "live")
    database.add_all([
        Deposit(id="paid", user_id=user.id, method="coinpayments", mode="live", status="completed", amount_micros=10_000_000),
        LedgerEntry(user_id=user.id, kind="coinpayments_deposit", mode="live", amount_micros=10_000_000, idempotency_key="deposit:paid"),
        LedgerEntry(user_id=user.id, kind="round_winner_payout", mode="live", amount_micros=45_123, idempotency_key="winner:live"),
        LedgerEntry(user_id=user.id, kind="round_winner_payout", mode="demo", amount_micros=999_999, idempotency_key="winner:demo"),
        LedgerEntry(kind="round_fund", mode="live", amount_micros=7_501, idempotency_key="fund:live"),
        LedgerEntry(kind="round_fund", mode="demo", amount_micros=900_000, idempotency_key="fund:demo"),
    ])
    withdrawal = await economy.create_withdrawal(db, user, 500, "coinpayments", destination="network:wallet", request_key=str(uuid4()))
    database.flush()
    page = await admin_activity.activity_page(db, mode="live", limit=50)
    assert page["total"] == 4
    assert {row["kind"] for row in page["transactions"]} == {"hosted_deposit", "withdrawal", "round_winner_payout", "round_fund"}
    assert all(row["mode"] == "live" for row in page["transactions"])
    payout_request = next(row for row in page["transactions"] if row["source"] == "withdrawal")
    assert payout_request["id"] == withdrawal.id and payout_request["destination"] == "network:wallet"
    assert payout_request["amount_micros"] == -5_000_000
    stats = await admin_activity.user_lifetime_stats(db, user.id)
    assert stats["player_payouts_micros"] == 45_123
    assert stats["pending_withdrawals_micros"] == 5_000_000
    report = await admin_reporting.overview(db, "all", datetime.now(timezone.utc))
    assert report["mode"] == "live"
    assert report["capital"]["wallet_micros"] == 20_000_000
    assert report["totals"]["revenue_micros"] == 7_501
    assert report["totals"]["player_payouts_micros"] == 45_123
