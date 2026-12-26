from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app import economy
from app.admin_reporting import overview
from app.database import Base
from app.models import Kill, LedgerEntry, Participant, Round, Tier, User, Wallet
from app.round_recovery import void_interrupted_round


@pytest.fixture
def economy_session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as database:
        yield database, AsyncMock(spec=AsyncSession, wraps=database)
    engine.dispose()


def create_round(database, *, tickets=1, balance=0):
    user = User(id="player", display_name="Test player", password_hash="fixture", referral_code="PLAYER")
    wallet = Wallet(user_id=user.id, tickets_1=tickets, balance_micros=balance)
    row = Round(id="round", tier_cents=1, mode=economy.wallet_mode())
    database.add_all([user, wallet, row, Tier(cents=1, label_ar="entry")])
    database.flush()
    return row, user, wallet


def start_round(row):
    row.state = "running"
    row.started_at = datetime.now(timezone.utc)


async def test_bot_reservation_requires_a_linked_human_and_one_cent_cash_star_round(economy_session):
    database, db = economy_session
    row, user, wallet = create_round(database)
    database.add_all([
        Round(id="other-tier", tier_cents=10),
        Round(id="legacy", tier_cents=1, cash_star_rewards=False),
    ])
    database.flush()
    args = {"participant_id": "bot", "display_name": "Bot"}

    with pytest.raises(RuntimeError, match="no eligible human"):
        await economy.reserve_bot_entry(db, row.id, 1, **args)
    with pytest.raises(RuntimeError, match="not eligible"):
        await economy.reserve_bot_entry(db, "other-tier", 10, **args)
    with pytest.raises(RuntimeError, match="not eligible"):
        await economy.reserve_bot_entry(db, "legacy", 1, **args)
    assert not database.scalars(select(Participant)).all()
    assert not database.scalars(select(LedgerEntry)).all()

    await economy.reserve_entry(db, user, row.id, 1, participant_id="human")
    bot = await economy.reserve_bot_entry(db, row.id, 1, **args)
    assert (bot.user_id, bot.is_bot, bot.entry_source, bot.bounty_micros, bot.platform_micros) == (None, True, "bot", 5_000, 0)
    start_round(row)
    assert (await economy.reserve_bot_entry(db, row.id, 1, **args)).id == bot.id
    with pytest.raises(RuntimeError, match="no eligible human"):
        await economy.reserve_bot_entry(db, row.id, 1, **{**args, "participant_id": "late-bot"})
    with pytest.raises(RuntimeError, match="does not match"):
        await economy.reserve_bot_entry(db, row.id, 1, **{**args, "participant_id": "human"})
    sponsored = database.scalars(select(LedgerEntry).where(LedgerEntry.kind == economy.BOT_FUNDING_KIND)).all()
    assert len(sponsored) == 1
    assert (sponsored[0].amount_micros, sponsored[0].bonus_amount_micros, sponsored[0].mode) == (-5_000, 0, row.mode)
    assert sponsored[0].user_id is None and sponsored[0].round_id == row.id
    assert wallet.tickets_1 == 0 and wallet.balance_micros == 0


@pytest.mark.parametrize("payout", [0, 7_500])
async def test_bot_cashout_stays_in_fund_and_real_prizes_conserve_sponsorship(economy_session, payout):
    database, db = economy_session
    row, user, wallet = create_round(database)
    human = await economy.reserve_entry(db, user, row.id, 1, participant_id="human")
    bots = [
        await economy.reserve_bot_entry(db, row.id, 1, participant_id=f"bot-{index}", display_name=f"Bot {index}")
        for index in range(4)
    ]
    start_round(row)
    # A legacy bot and an explicit seat without its sponsorship cannot mint more stars.
    database.add_all([
        Participant(
            id="legacy-bot", round_id=row.id, is_bot=True, entry_source="cash",
            display_name="Legacy", bounty_micros=5_000, platform_micros=0,
        ),
        Participant(
            id="unfunded-bot", round_id=row.id, is_bot=True, entry_source=economy.BOT_ENTRY_SOURCE,
            display_name="Unfunded", bounty_micros=5_000, platform_micros=0,
        ),
    ])
    database.flush()
    assert await economy.unclaimed_round_bounty(db, row.id) == (25_000, 0)
    # A bot may kill a participant and its successful exit creates no player credit.
    await economy.record_star_drop(db, row.id, bots[0].id, bots[1].id, 5_000)
    await economy.settle_bot_outcome(db, bots[0].id, state="cashed_out", stars=2, kills=1)
    await economy.settle_bot_outcome(db, bots[0].id, state="cashed_out", stars=2, kills=1)
    assert (bots[0].earnings_micros, bots[0].round_score_micros, bots[0].collected_stars) == (0, 0, 2)
    assert await economy.unclaimed_round_bounty(db, row.id) == (25_000, 0)

    if payout:
        await economy.record_star_drop(db, row.id, human.id, bots[2].id, 6_875)
        receipt = await economy.settle_cashout(db, human.id, payout, 8, 0, 1)
        assert receipt.balance_micros == receipt.payout_micros == payout
    else:
        await economy.record_star_drop(db, row.id, bots[3].id, human.id, 5_000)
        await economy.settle_bot_outcome(db, bots[3].id, state="survived", stars=2, kills=1)
        assert bots[3].earnings_micros == 0

    assert await economy.settle_round_fund(db, row.id) == 25_000 - payout
    assert await economy.settle_round_fund(db, row.id) == 25_000 - payout
    database.flush()
    ledger = database.scalars(select(LedgerEntry).where(LedgerEntry.round_id == row.id)).all()
    assert len([entry for entry in ledger if entry.kind == economy.BOT_FUNDING_KIND]) == 4
    assert len([entry for entry in ledger if entry.kind == "round_fund"]) == 1
    assert sum(entry.amount_micros for entry in ledger if entry.user_id is None) == -payout
    assert sum(entry.amount_micros for entry in ledger if entry.user_id is not None) == payout
    assert len(database.scalars(select(Wallet)).all()) == 1 and wallet.balance_micros == payout
    persisted_kill = database.scalar(select(Kill).where(Kill.victim_participant_id == bots[1].id))
    assert persisted_kill.killer_participant_id == bots[0].id

    report = await overview(db, "all", datetime.now(timezone.utc) + timedelta(seconds=1))
    assert report["totals"]["entries_count"] == 1 and report["totals"]["archived_entries_count"] == 0
    assert report["totals"]["promo_cost_micros"] == 25_000
    assert report["totals"]["other_revenue_adjustment_micros"] == 0
    assert report["totals"]["game_fund_micros"] == 25_000 - payout
    assert report["totals"]["revenue_micros"] == -payout


async def test_void_restores_human_entry_keeps_paid_cashout_and_unwinds_bot_sponsorship(economy_session):
    database, db = economy_session
    row, user, wallet = create_round(database, tickets=0, balance=100_000)
    human = await economy.reserve_entry(db, user, row.id, 1, participant_id="human")
    killed = await economy.reserve_bot_entry(db, row.id, 1, participant_id="killed", display_name="Bot one")
    waiting = await economy.reserve_bot_entry(db, row.id, 1, participant_id="waiting", display_name="Bot two")
    start_round(row)
    await economy.record_star_drop(db, row.id, human.id, killed.id, 5_000)
    await economy.settle_cashout(db, human.id, 3_000, 4, 0, 1)
    assert wallet.balance_micros == 93_000

    assert await void_interrupted_round(db, row.id)
    assert not await void_interrupted_round(db, row.id)
    assert row.state == killed.state == waiting.state == "voided"
    assert human.state == "cashed_out" and human.earnings_micros == 3_000
    assert wallet.balance_micros == 103_000
    ledger = database.scalars(select(LedgerEntry).where(LedgerEntry.round_id == row.id)).all()
    refunds = [entry for entry in ledger if entry.kind == "round_void_refund"]
    assert [(entry.user_id, entry.amount_micros) for entry in refunds] == [(user.id, 10_000)]
    assert sum(entry.amount_micros for entry in ledger if entry.user_id is None) == -3_000
    assert sum(entry.amount_micros for entry in ledger) == 0
