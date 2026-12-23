from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app import economy
from app.database import Base
from app.models import LedgerEntry, Participant, Round, Tier, User, Wallet
from app.round_recovery import void_interrupted_round


@pytest.mark.parametrize("cash_stars", [False, True])
async def test_interruption_restores_cash_bonus_and_tickets_once_and_keeps_completed_star_payout(cash_stars):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine, expire_on_commit=False) as database:
            db = AsyncMock(spec=AsyncSession, wraps=database)
            players = [
                User(id="cash", display_name="cash", password_hash="hash", referral_code="cash"),
                User(id="ticket", display_name="ticket", password_hash="hash", referral_code="ticket"),
            ]
            database.add_all(players)
            database.add_all([
                Wallet(user_id="cash", balance_micros=100_000, bonus_balance_micros=3_501, tickets_1=0),
                Wallet(user_id="ticket", balance_micros=20_000, bonus_balance_micros=40_001, tickets_1=50),
                Tier(cents=1, label_ar="entry"),
                Round(id="interrupted", tier_cents=1, state="running", cash_star_rewards=cash_stars),
                Round(id="complete", tier_cents=1, state="complete"),
            ])
            database.flush()
            cash = await economy.reserve_entry(db, players[0], "interrupted", 1, participant_id="cash")
            ticket = await economy.reserve_entry(db, players[1], "interrupted", 1, participant_id="ticket")
            power = {
                "user_id": "ticket", "round_id": "interrupted", "participant_id": ticket.id,
                "item_code": "speed", "request_id": "speed-request",
            }
            assert await economy.purchase_arena_power(db, **power) == (True, 10_001, 0)
            assert await economy.purchase_arena_power(db, **power) == (False, 10_001, 0)
            bonus_payout = 0 if cash_stars else 2_000
            cash_payout = 3_000 - bonus_payout
            await economy.settle_cashout(db, ticket.id, 3_000, 3, 0, 0, bonus_round_score_micros=bonus_payout)
            assert database.get(Wallet, "cash").balance_micros == 93_501
            assert database.get(Wallet, "ticket").balance_micros == 10_001 + cash_payout

            assert await void_interrupted_round(db, "interrupted")
            assert not await void_interrupted_round(db, "interrupted")
            assert not await void_interrupted_round(db, "complete")
            assert database.get(Wallet, "cash").balance_micros == 100_000
            assert database.get(Wallet, "cash").bonus_balance_micros == 3_501
            assert database.get(Wallet, "ticket").balance_micros == 20_000 + cash_payout
            assert database.get(Wallet, "ticket").bonus_balance_micros == 40_001 + bonus_payout
            assert database.get(Wallet, "ticket").tickets_1 == 50
            assert database.get(Round, "interrupted").state == "voided"
            assert database.get(Participant, cash.id).state == "voided"
            assert database.get(Participant, ticket.id).state == "cashed_out"
            refunds = database.scalars(select(LedgerEntry).where(LedgerEntry.kind == "round_void_refund")).all()
            assert {(row.user_id, row.amount_micros, row.bonus_amount_micros) for row in refunds} == {
                ("cash", 10_000, 3_501), ("ticket", 50_000, 40_001),
            }
            adjustments = database.scalars(select(LedgerEntry).where(LedgerEntry.kind == "round_void_reconciliation")).all()
            expected_adjustments = {(501, 0), (-3_501, -3_501)} if cash_stars else {(-4_250, 0), (1_250, 1_250)}
            assert {(row.amount_micros, row.bonus_amount_micros) for row in adjustments} == expected_adjustments
            total, bonus = database.execute(select(
                func.sum(LedgerEntry.amount_micros), func.sum(LedgerEntry.bonus_amount_micros),
            ).where(LedgerEntry.round_id == "interrupted")).one()
            assert (total, bonus) == (0, 0)
    finally:
        engine.dispose()
