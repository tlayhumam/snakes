from datetime import datetime, timedelta, timezone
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
from app.models import AppSetting, LedgerEntry, User, Wallet, Withdrawal, WithdrawalQuote
from app.schemas import WithdrawalInput, WithdrawalQuoteInput


@pytest.fixture
def reservation(monkeypatch):
    configuration = SimpleNamespace(live_payments_enabled=True, auto_withdrawals_enabled=True)
    monkeypatch.setattr(economy, "get_settings", lambda: configuration)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as database:
        user = User(id="owner", display_name="Owner", password_hash="hash", referral_code="OWNER")
        other = User(id="other", display_name="Other", password_hash="hash", referral_code="OTHER")
        wallet = Wallet(user_id=user.id, balance_micros=10_000_000, locked_micros=0)
        database.add_all([user, other, wallet, Wallet(user_id=other.id), AppSetting(key="core", value={"withdrawal_fee_bps": 250})])
        database.flush()
        yield database, AsyncMock(spec=AsyncSession, wraps=database), user, wallet, configuration
    engine.dispose()


def issue_quote(database, user_id="owner", **changes):
    fields = {
        "id":str(uuid4()), "user_id":user_id, "amount_micros":5_000_000, "fee_micros":125_000,
        "payout_currency":"LTC", "payout_address":"approved-wallet-address", "payout_tag":None,
        "payout_amount_units":6_000_000, "payout_fee_units":1_000, "payout_rate_usd":"81.25",
        "expires_at":datetime.now(timezone.utc)+timedelta(seconds=120),
    }
    fields.update(changes)
    quote = WithdrawalQuote(**fields)
    database.add(quote)
    database.flush()
    return quote


async def test_auto_reservation_uses_owned_quote_and_holds_once_before_payout(reservation):
    database, db, user, wallet, config = reservation
    quote = issue_quote(database)
    key = str(uuid4())
    row = await economy.create_withdrawal(db, user, 500, "coinpayments", request_key=key, quote_id=quote.id)
    assert row.automation and row.status == "queued" and row.mode == "live"
    assert row.quote_id == quote.id and row.destination == quote.payout_address
    assert (row.payout_currency, row.payout_address, row.payout_amount_units, row.payout_fee_units, row.payout_rate_usd) == (
        "LTC", "approved-wallet-address", 6_000_000, 1_000, "81.25",
    )
    assert row.fee_micros == 125_000
    assert (wallet.balance_micros, wallet.locked_micros) == (5_000_000, 5_000_000)
    quote.expires_at = datetime.now(timezone.utc)-timedelta(seconds=1)
    config.auto_withdrawals_enabled = False
    assert await economy.create_withdrawal(db, user, 500, "coinpayments", request_key=key, quote_id=quote.id) is row
    assert (wallet.balance_micros, wallet.locked_micros) == (5_000_000, 5_000_000)
    rows = database.scalars(select(LedgerEntry)).all()
    assert len(rows) == 1 and rows[0].kind == "withdrawal_hold" and rows[0].amount_micros == -5_000_000


async def test_quote_reuse_and_key_parameter_changes_cannot_reserve_twice(reservation):
    database, db, user, wallet, _ = reservation
    quote = issue_quote(database)
    key = str(uuid4())
    await economy.create_withdrawal(db, user, 500, "coinpayments", request_key=key, quote_id=quote.id)
    for request in (
        {"request_key":str(uuid4()), "quote_id":quote.id},
        {"request_key":key, "quote_id":str(uuid4())},
        {"request_key":key, "quote_id":quote.id, "amount_cents":600},
        {"request_key":key, "quote_id":quote.id, "destination":"altered-address"},
    ):
        values = {"amount_cents":500, "method":"coinpayments", **request}
        with pytest.raises(HTTPException) as error:
            await economy.create_withdrawal(db, user, **values)
        assert error.value.status_code == 409
    assert (wallet.balance_micros, wallet.locked_micros) == (5_000_000, 5_000_000)
    assert len(database.scalars(select(Withdrawal)).all()) == 1
    assert len(database.scalars(select(LedgerEntry)).all()) == 1


async def test_foreign_expired_and_mismatched_quotes_leave_wallet_untouched(reservation):
    database, db, user, wallet, _ = reservation
    bad_quotes = [
        issue_quote(database, user_id="other"),
        issue_quote(database, expires_at=datetime.now(timezone.utc)-timedelta(seconds=1)),
        issue_quote(database, amount_micros=6_000_000),
        issue_quote(database, payout_amount_units=0),
        issue_quote(database, fee_micros=5_000_000),
    ]
    for quote in bad_quotes:
        with pytest.raises(HTTPException):
            await economy.create_withdrawal(db, user, 500, "coinpayments", request_key=str(uuid4()), quote_id=quote.id)
    assert (wallet.balance_micros, wallet.locked_micros) == (10_000_000, 0)
    assert not database.scalars(select(Withdrawal)).all()
    assert not database.scalars(select(LedgerEntry)).all()


async def test_separate_requests_cannot_spend_already_locked_wallet_funds(reservation):
    database, db, user, wallet, _ = reservation
    wallet.balance_micros = 8_000_000
    first, second = issue_quote(database), issue_quote(database)
    await economy.create_withdrawal(db, user, 500, "coinpayments", request_key=str(uuid4()), quote_id=first.id)
    with pytest.raises(HTTPException) as insufficient:
        await economy.create_withdrawal(db, user, 500, "coinpayments", request_key=str(uuid4()), quote_id=second.id)
    assert insufficient.value.status_code == 409
    assert (wallet.balance_micros, wallet.locked_micros) == (3_000_000, 5_000_000)
    assert len(database.scalars(select(Withdrawal)).all()) == 1


def test_payout_input_rejects_authoritative_fields_and_normalizes_network_address():
    quote = WithdrawalQuoteInput(amount_cents=500, currency=" ltc ", address="  wallet-address  ", destination_tag=" 123 ")
    assert quote.currency == "LTC" and quote.address == "wallet-address" and quote.destination_tag == "123"
    for changed in (
        {"amount_cents":True}, {"amount_cents":-500}, {"currency":"../LTC"},
        {"address":"wallet address"}, {"destination_tag":"bad\nvalue"}, {"payout_amount_units":10_000_000},
    ):
        with pytest.raises(ValidationError):
            WithdrawalQuoteInput(**{"amount_cents":500, "currency":"LTC", "address":"wallet-address", **changed})
    with pytest.raises(ValidationError):
        WithdrawalInput(amount_cents=500, method="coinpayments", quote_id=uuid4(), idempotency_key=uuid4(), balance_micros=100_000_000)


async def test_play_credit_cannot_fund_an_automated_withdrawal_even_with_a_valid_quote(reservation):
    database, db, user, wallet, _ = reservation
    wallet.balance_micros = 4_999_999
    wallet.bonus_balance_micros = 100_000_000
    quote = issue_quote(database)
    with pytest.raises(HTTPException) as insufficient:
        await economy.create_withdrawal(db, user, 500, "coinpayments", request_key=str(uuid4()), quote_id=quote.id)
    assert insufficient.value.status_code == 409
    assert (wallet.balance_micros, wallet.bonus_balance_micros, wallet.locked_micros) == (4_999_999, 100_000_000, 0)
    assert not database.scalars(select(Withdrawal)).all()
    assert not database.scalars(select(LedgerEntry)).all()


async def test_cash_reservation_and_retry_never_touch_play_credit(reservation):
    database, db, user, wallet, _ = reservation
    wallet.balance_micros = 5_000_000
    wallet.bonus_balance_micros = 100_000_000
    quote = issue_quote(database)
    key = str(uuid4())
    first = await economy.create_withdrawal(db, user, 500, "coinpayments", request_key=key, quote_id=quote.id)
    retry = await economy.create_withdrawal(db, user, 500, "coinpayments", request_key=key, quote_id=quote.id)
    assert first.id == retry.id
    assert (wallet.balance_micros, wallet.bonus_balance_micros, wallet.locked_micros) == (0, 100_000_000, 5_000_000)
    entries = database.scalars(select(LedgerEntry)).all()
    assert len(entries) == 1 and entries[0].bonus_amount_micros == 0


async def test_quote_rejects_credit_without_contacting_payment_provider(reservation, monkeypatch):
    from app import payouts

    _, db, user, wallet, _ = reservation
    wallet.balance_micros = 0
    wallet.bonus_balance_micros = 100_000_000
    monkeypatch.setattr(payouts, "automatic_enabled", lambda: True)
    monkeypatch.setattr(payouts, "policy", AsyncMock(return_value=(500, 0, True)))
    provider = AsyncMock(side_effect=AssertionError("No provider call should occur for ineligible credit"))
    monkeypatch.setattr(payouts, "catalog", provider)
    with pytest.raises(HTTPException) as insufficient:
        await payouts.make_quote(db, user, WithdrawalQuoteInput(amount_cents=500, currency="LTC", address="wallet-address"))
    assert insufficient.value.status_code == 409
    provider.assert_not_awaited()
