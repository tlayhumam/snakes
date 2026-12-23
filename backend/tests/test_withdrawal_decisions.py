from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app import main
from app.database import Base
from app.models import AuditEvent, LedgerEntry, User, Wallet, Withdrawal
from app.schemas import WithdrawalDecision


async def test_live_approval_requires_reference_and_records_one_fee_across_retry(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine, expire_on_commit=False) as database:
            db = AsyncMock(spec=AsyncSession, wraps=database)
            admin = User(id="admin", display_name="admin", role="admin", password_hash="hash", referral_code="admin")
            player = User(id="player", display_name="player", password_hash="hash", referral_code="player")
            wallet = Wallet(user_id="player", balance_micros=5_000_000, locked_micros=5_000_000)
            row = Withdrawal(id="withdrawal", user_id="player", amount_micros=5_000_000, fee_micros=50_000,
                             method="coinpayments", mode="live", status="pending", destination="USDT TRC20 address")
            database.add_all([admin, player, wallet, row])
            database.flush()

            async def transaction(work):
                result = await work(db)
                database.flush()
                return result
            monkeypatch.setattr(main, "run_transaction", transaction)

            with pytest.raises(HTTPException) as missing:
                await main.decide_withdrawal(row.id, WithdrawalDecision(decision="approved"), admin)
            assert missing.value.status_code == 422
            assert row.status == "pending" and wallet.locked_micros == 5_000_000
            payload = WithdrawalDecision(decision="approved", payout_reference="bank-transfer-reference")
            assert (await main.decide_withdrawal(row.id, payload, admin))["status"] == "approved"
            assert (await main.decide_withdrawal(row.id, payload, admin))["status"] == "approved"
            assert wallet.balance_micros == 5_000_000 and wallet.locked_micros == 0
            assert row.payout_reference == payload.payout_reference
            fees = database.scalars(select(LedgerEntry)).all()
            assert len(fees) == 1 and fees[0].kind == "withdrawal_fee" and fees[0].amount_micros == 50_000
            assert fees[0].mode == "live"
            assert len(database.scalars(select(AuditEvent)).all()) == 1
            with pytest.raises(HTTPException) as changed:
                await main.decide_withdrawal(row.id, WithdrawalDecision(decision="rejected"), admin)
            assert changed.value.status_code == 409
            assert wallet.balance_micros == 5_000_000
    finally:
        engine.dispose()


async def test_manual_rejection_restores_cash_once_and_preserves_play_credit(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine, expire_on_commit=False) as database:
            db = AsyncMock(spec=AsyncSession, wraps=database)
            admin = User(id="admin", display_name="admin", role="admin", password_hash="hash", referral_code="admin")
            player = User(id="player", display_name="player", password_hash="hash", referral_code="player")
            wallet = Wallet(user_id="player", balance_micros=0, bonus_balance_micros=2_000_000, locked_micros=5_000_000)
            row = Withdrawal(id="withdrawal", user_id="player", amount_micros=5_000_000,
                             method="coinpayments", mode="live", status="pending")
            database.add_all([admin, player, wallet, row])
            database.flush()

            async def transaction(work):
                result = await work(db)
                database.flush()
                return result

            monkeypatch.setattr(main, "run_transaction", transaction)
            decision = WithdrawalDecision(decision="rejected")
            assert (await main.decide_withdrawal(row.id, decision, admin))["status"] == "rejected"
            assert (await main.decide_withdrawal(row.id, decision, admin))["status"] == "rejected"
            assert (wallet.balance_micros, wallet.bonus_balance_micros, wallet.locked_micros) == (5_000_000, 2_000_000, 0)
            refund = database.scalars(select(LedgerEntry)).one()
            assert (refund.kind, refund.amount_micros, refund.bonus_amount_micros) == ("withdrawal_refund", 5_000_000, 0)
            assert refund.idempotency_key == "withdrawal-refund:withdrawal"
            assert len(database.scalars(select(AuditEvent)).all()) == 1
    finally:
        engine.dispose()
