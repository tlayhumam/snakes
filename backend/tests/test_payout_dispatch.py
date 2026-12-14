from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app import payouts
from app.coinpayments_payouts import CoinRate, ProviderRejected, ProviderUnavailable, SubmittedWithdrawal, WithdrawalInfo
from app.database import Base
from app.models import AuditEvent, LedgerEntry, User, Wallet, Withdrawal, WithdrawalQuote


@pytest.fixture
def dispatch(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    clock = {"now": datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)}
    configuration = SimpleNamespace(
        live_payments_enabled=True, auto_withdrawals_enabled=True,
        frontend_origin="https://example.test",
    )
    with Session(engine, expire_on_commit=False) as database:
        db = AsyncMock(spec=AsyncSession, wraps=database)
        user = User(id="owner", display_name="Owner", password_hash="hash", referral_code="OWNER")
        wallet = Wallet(user_id=user.id, balance_micros=5_000_000, locked_micros=5_000_000)
        quote = WithdrawalQuote(
            id=str(uuid4()), user_id=user.id, amount_micros=5_000_000, fee_micros=125_000,
            payout_currency="LTC", payout_address="approved-wallet-address", payout_tag=None,
            payout_amount_units=6_000_000, payout_fee_units=1_000, payout_rate_usd="81.25",
            expires_at=clock["now"] + timedelta(seconds=120),
        )
        row = Withdrawal(
            id=str(uuid4()), user_id=user.id, amount_micros=quote.amount_micros, fee_micros=quote.fee_micros,
            method="coinpayments", status="queued", mode="live", automation=True,
            quote_id=quote.id, destination=quote.payout_address, request_key=str(uuid4()),
            payout_currency=quote.payout_currency, payout_address=quote.payout_address,
            payout_tag=quote.payout_tag, payout_amount_units=quote.payout_amount_units,
            payout_fee_units=quote.payout_fee_units, payout_rate_usd=quote.payout_rate_usd,
        )
        database.add_all([user, wallet, quote, row])
        database.flush()
        database.add(LedgerEntry(
            user_id=user.id, kind="withdrawal_hold", amount_micros=-row.amount_micros,
            mode="live", idempotency_key=f"withdrawal:{row.id}",
        ))
        database.commit()

        @asynccontextmanager
        async def session():
            yield db

        async def transaction(work):
            try:
                result = await work(db)
                database.commit()
                return result
            except Exception:
                database.rollback()
                raise

        rate = CoinRate("LTC", "Litecoin", Decimal(".001"), 1_000, int(clock["now"].timestamp()), False, "online", True, False)
        configured = object()
        monkeypatch.setattr(payouts, "SessionLocal", session)
        monkeypatch.setattr(payouts, "run_transaction", transaction)
        monkeypatch.setattr(payouts, "now_utc", lambda: clock["now"])
        monkeypatch.setattr(payouts, "get_settings", lambda: configuration)
        monkeypatch.setattr(payouts, "credentials", lambda: configured)
        monkeypatch.setattr(payouts.provider, "credentials_for", lambda _: configured)
        monkeypatch.setattr(payouts.provider, "fetch_balances", AsyncMock(return_value={"LTC":10_000_000}))
        monkeypatch.setattr(payouts.provider, "fetch_rates", AsyncMock(return_value={"LTC":rate}))
        monkeypatch.setattr(payouts.provider, "create_withdrawal", AsyncMock(return_value=SubmittedWithdrawal("provider-id", 1, 6_000_000)))
        monkeypatch.setattr(payouts.provider, "fetch_withdrawal_info", AsyncMock())
        monkeypatch.setattr(payouts.provider, "fetch_withdrawal_history", AsyncMock(return_value=[]))
        yield SimpleNamespace(database=database, db=db, row=row, wallet=wallet, quote=quote, clock=clock,
                              configuration=configuration, rates={"LTC":rate}, configured=configured)
    engine.dispose()


def provider_info(row, **changes):
    values = {
        "provider_id":"provider-id", "status":2, "currency":"LTC", "amount_units":5_999_000,
        "address":"approved-wallet-address", "destination_tag":None, "transaction_id":"chain-transaction",
        "note":f"snickz-withdrawal:{row.id}", "created_at":1_797_328_800,
    }
    return WithdrawalInfo(**(values | changes))


def ledger(dispatch, kind):
    return dispatch.database.scalars(select(LedgerEntry).where(LedgerEntry.kind == kind)).all()


async def test_claim_can_be_taken_only_once_without_releasing_funds(dispatch):
    first = await payouts.claim(dispatch.db, dispatch.row.id)
    assert first is dispatch.row and first.status == "submitting"
    assert first.submitted_at == dispatch.clock["now"] and first.updated_at == dispatch.clock["now"]
    assert await payouts.claim(dispatch.db, dispatch.row.id) is None
    assert (dispatch.wallet.balance_micros, dispatch.wallet.locked_micros) == (5_000_000, 5_000_000)
    payouts.provider.create_withdrawal.assert_not_awaited()


async def test_submission_happens_once_and_uses_only_saved_quote_fields(dispatch):
    await payouts.submit_queued(dispatch.row.id)
    await payouts.submit_queued(dispatch.row.id)
    payouts.provider.create_withdrawal.assert_awaited_once_with(
        dispatch.configured, currency="LTC", address="approved-wallet-address", coin_amount="0.06000000",
        withdrawal_id=dispatch.row.id, ipn_url="https://example.test/api/withdrawals/coinpayments/ipn", destination_tag=None,
    )
    assert dispatch.row.status == "submitted" and dispatch.row.provider_withdrawal_id == "provider-id"
    assert (dispatch.wallet.balance_micros, dispatch.wallet.locked_micros) == (5_000_000, 5_000_000)


async def test_duplicate_completion_and_late_refund_do_not_settle_twice(dispatch):
    await payouts.submit_queued(dispatch.row.id)
    complete = provider_info(dispatch.row)
    await payouts.apply_provider_state(dispatch.db, dispatch.row.id, complete)
    await payouts.apply_provider_state(dispatch.db, dispatch.row.id, complete)
    await payouts.refund(dispatch.db, dispatch.row.id, "late-rejection")
    assert dispatch.row.status == "approved" and dispatch.row.payout_reference == "chain-transaction"
    assert (dispatch.wallet.balance_micros, dispatch.wallet.locked_micros) == (5_000_000, 0)
    fees = ledger(dispatch, "withdrawal_fee")
    assert len(fees) == 1 and fees[0].amount_micros == 125_000
    assert not ledger(dispatch, "withdrawal_refund")
    assert len(dispatch.database.scalars(select(AuditEvent).where(AuditEvent.action == "withdrawal.approved")).all()) == 1


async def test_duplicate_refund_and_late_completion_cannot_credit_twice(dispatch):
    await payouts.refund(dispatch.db, dispatch.row.id, "provider_cancelled")
    await payouts.refund(dispatch.db, dispatch.row.id, "provider_cancelled")
    await payouts.apply_provider_state(dispatch.db, dispatch.row.id, provider_info(dispatch.row))
    assert dispatch.row.status == "rejected"
    assert (dispatch.wallet.balance_micros, dispatch.wallet.locked_micros) == (10_000_000, 0)
    refunds = ledger(dispatch, "withdrawal_refund")
    assert len(refunds) == 1 and refunds[0].amount_micros == 5_000_000
    assert not ledger(dispatch, "withdrawal_fee")


async def test_explicit_provider_rejection_returns_entire_hold_once(dispatch):
    payouts.provider.create_withdrawal.side_effect = ProviderRejected("invalid_destination")
    await payouts.submit_queued(dispatch.row.id)
    await payouts.submit_queued(dispatch.row.id)
    payouts.provider.create_withdrawal.assert_awaited_once()
    assert dispatch.row.status == "rejected" and dispatch.row.provider_error == "invalid_destination"
    assert (dispatch.wallet.balance_micros, dispatch.wallet.locked_micros) == (10_000_000, 0)
    assert len(ledger(dispatch, "withdrawal_refund")) == 1


async def test_ambiguous_submission_keeps_hold_and_recovers_by_unique_history_without_resend(dispatch):
    payouts.provider.create_withdrawal.side_effect = ProviderUnavailable()
    await payouts.submit_queued(dispatch.row.id)
    assert dispatch.row.status == "needs_review" and dispatch.row.provider_error == "submission_uncertain"
    assert dispatch.row.provider_withdrawal_id is None
    assert (dispatch.wallet.balance_micros, dispatch.wallet.locked_micros) == (5_000_000, 5_000_000)
    await payouts.submit_queued(dispatch.row.id)
    payouts.provider.fetch_withdrawal_history.return_value = [provider_info(dispatch.row)]
    await payouts.sync_withdrawal(dispatch.row.id)
    await payouts.sync_withdrawal(dispatch.row.id)
    payouts.provider.create_withdrawal.assert_awaited_once()
    payouts.provider.fetch_withdrawal_history.assert_awaited_once()
    assert dispatch.row.status == "approved" and dispatch.row.provider_withdrawal_id == "provider-id"
    assert (dispatch.wallet.balance_micros, dispatch.wallet.locked_micros) == (5_000_000, 0)
    assert len(ledger(dispatch, "withdrawal_fee")) == 1 and not ledger(dispatch, "withdrawal_refund")


async def test_ambiguous_history_with_multiple_matches_never_resends_or_refunds(dispatch):
    payouts.provider.create_withdrawal.side_effect = ProviderUnavailable()
    await payouts.submit_queued(dispatch.row.id)
    payouts.provider.fetch_withdrawal_history.return_value = [
        provider_info(dispatch.row), provider_info(dispatch.row, provider_id="second-provider-id"),
    ]
    await payouts.sync_withdrawal(dispatch.row.id)
    await payouts.submit_queued(dispatch.row.id)
    assert dispatch.row.status == "needs_review" and dispatch.row.provider_withdrawal_id is None
    assert (dispatch.wallet.balance_micros, dispatch.wallet.locked_micros) == (5_000_000, 5_000_000)
    payouts.provider.create_withdrawal.assert_awaited_once()
    assert not ledger(dispatch, "withdrawal_refund")


async def test_restart_marks_inflight_submission_uncertain_without_resend(dispatch):
    dispatch.row.status = "submitting"
    dispatch.row.submitted_at = dispatch.clock["now"]
    dispatch.database.commit()
    await payouts.recover_submitting()
    await payouts.submit_queued(dispatch.row.id)
    assert dispatch.row.status == "needs_review" and dispatch.row.provider_error == "submission_uncertain"
    assert (dispatch.wallet.balance_micros, dispatch.wallet.locked_micros) == (5_000_000, 5_000_000)
    payouts.provider.create_withdrawal.assert_not_awaited()


async def test_expired_queued_quote_refunds_without_contacting_provider(dispatch):
    dispatch.quote.expires_at = dispatch.clock["now"] - timedelta(seconds=1)
    dispatch.database.commit()
    await payouts.submit_queued(dispatch.row.id)
    assert dispatch.row.status == "rejected" and dispatch.row.provider_error == "quote_expired"
    assert (dispatch.wallet.balance_micros, dispatch.wallet.locked_micros) == (10_000_000, 0)
    assert len(ledger(dispatch, "withdrawal_refund")) == 1
    payouts.provider.create_withdrawal.assert_not_awaited()
    payouts.provider.fetch_balances.assert_not_awaited()


async def test_quote_expiring_during_preflight_cannot_be_submitted(dispatch):
    async def delayed_rates(_):
        dispatch.clock["now"] += timedelta(seconds=121)
        return dispatch.rates
    payouts.provider.fetch_rates.side_effect = delayed_rates
    await payouts.submit_queued(dispatch.row.id)
    assert dispatch.row.status == "rejected" and dispatch.row.provider_error == "quote_expired"
    assert (dispatch.wallet.balance_micros, dispatch.wallet.locked_micros) == (10_000_000, 0)
    payouts.provider.create_withdrawal.assert_not_awaited()


@pytest.mark.parametrize("changes,error", [
    ({"currency":"BTC"}, "provider_amount_mismatch"),
    ({"amount_units":6_000_001}, "provider_amount_mismatch"),
    ({"amount_units":5_998_999}, "provider_amount_mismatch"),
    ({"address":"different-wallet"}, "provider_destination_mismatch"),
    ({"destination_tag":"different-tag"}, "provider_destination_mismatch"),
    ({"transaction_id":None}, "provider_destination_mismatch"),
])
async def test_mismatched_confirmation_never_releases_reserved_wallet(dispatch, changes, error):
    await payouts.submit_queued(dispatch.row.id)
    await payouts.apply_provider_state(dispatch.db, dispatch.row.id, provider_info(dispatch.row, **changes))
    assert dispatch.row.status == "needs_review" and dispatch.row.provider_error == error
    assert (dispatch.wallet.balance_micros, dispatch.wallet.locked_micros) == (5_000_000, 5_000_000)
    assert not ledger(dispatch, "withdrawal_fee") and not ledger(dispatch, "withdrawal_refund")


async def test_preflight_failure_cannot_refund_an_already_submitted_request(dispatch):
    async def submitted_while_fetching(_):
        dispatch.row.status = "submitted"
        dispatch.row.provider_withdrawal_id = "provider-id"
        dispatch.database.commit()
        return dispatch.rates
    payouts.provider.fetch_rates.side_effect = submitted_while_fetching
    payouts.provider.fetch_balances.return_value = {"LTC":0}
    await payouts.submit_queued(dispatch.row.id)
    assert dispatch.row.status == "submitted"
    assert (dispatch.wallet.balance_micros, dispatch.wallet.locked_micros) == (5_000_000, 5_000_000)
    assert not ledger(dispatch, "withdrawal_refund")
    payouts.provider.create_withdrawal.assert_not_awaited()
