from unittest.mock import AsyncMock

from sqlalchemy import create_engine, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app import economy
from app.database import Base
from app.models import LedgerEntry, Participant, Round, Tier, User, Wallet
from app.round_recovery import void_interrupted_round


async def test_interruption_refunds_cash_and_tickets_once_and_keeps_completed_star_payout():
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
                Wallet(user_id="cash", balance_micros=100_000, tickets_1=0),
                Wallet(user_id="ticket", balance_micros=0, tickets_1=50),
                Tier(cents=1, label_ar="entry"),
                Round(id="interrupted", tier_cents=1, state="running"),
                Round(id="complete", tier_cents=1, state="complete"),
            ])
            database.flush()
            cash = await economy.reserve_entry(db, players[0], "interrupted", 1, participant_id="cash")
            ticket = await economy.reserve_entry(db, players[1], "interrupted", 1, participant_id="ticket")
            await economy.settle_cashout(db, ticket.id, 3_000, 3, 0, 0)
            assert database.get(Wallet, "cash").balance_micros == 90_000
            assert database.get(Wallet, "ticket").balance_micros == 3_000

            assert await void_interrupted_round(db, "interrupted")
            assert not await void_interrupted_round(db, "interrupted")
            assert not await void_interrupted_round(db, "complete")
            assert database.get(Wallet, "cash").balance_micros == 100_000
            assert database.get(Wallet, "ticket").balance_micros == 3_000
            assert database.get(Wallet, "ticket").tickets_1 == 50
            assert database.get(Round, "interrupted").state == "voided"
            assert database.get(Participant, cash.id).state == "voided"
            assert database.get(Participant, ticket.id).state == "cashed_out"
            assert database.scalar(select(func.count()).select_from(LedgerEntry).where(
                LedgerEntry.kind == "round_void_refund")) == 1
            assert database.scalar(select(func.sum(LedgerEntry.amount_micros)).where(
                LedgerEntry.round_id == "interrupted")) == 0
    finally:
        engine.dispose()
