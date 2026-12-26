import asyncio
import json
import math
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app import economy, game
from app.config import Settings
from app.database import Base
from app.models import Kill, LedgerEntry, Participant, Round, Tier, User, Wallet


class RecordingSocket:
    def __init__(self):
        self.messages = []
        self.changed = asyncio.Event()

    async def send_json(self, message):
        self.messages.append(message)
        self.changed.set()

    async def send_text(self, message):
        await self.send_json(json.loads(message))

    async def event(self, kind, **fields):
        async with asyncio.timeout(1):
            while True:
                self.changed.clear()
                for message in reversed(self.messages):
                    if message["type"] == kind and all(message.get(key) == value for key, value in fields.items()):
                        return message
                await self.changed.wait()


@pytest.fixture
def mixed_room(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as database:
        db = AsyncMock(spec=AsyncSession, wraps=database)
        clock = SimpleNamespace(now=100.0)
        settings = Settings(round_capacity=30, round_duration_seconds=300, live_payments_enabled=True)
        monkeypatch.setattr(game, "time", SimpleNamespace(monotonic=lambda: clock.now, time=lambda: clock.now))
        monkeypatch.setattr(game, "get_settings", lambda: settings)
        monkeypatch.setattr(economy, "get_settings", lambda: settings)
        monkeypatch.setattr(game.GameRoom, "_sync_hourly_coins", lambda room: None)

        async def transaction(callback):
            try:
                result = await callback(db)
                database.commit()
                return result
            except BaseException:
                database.rollback()
                raise

        monkeypatch.setattr(game, "run_transaction", transaction)

        async def start(bot_count=1):
            database.add(Tier(cents=1, label_ar="مبتدئ"))
            for name in ("alpha", "beta"):
                identity = f"user-{name}"
                database.add_all([
                    User(id=identity, display_name=name, password_hash="fixture", referral_code=identity),
                    Wallet(user_id=identity, balance_micros=50_000, tickets_1=0),
                ])
            database.commit()
            room = game.GameRoom("mixed-results", 1, minimum=2 + bot_count, bot_fill_enabled=True)
            room.queued = {
                name: game.QueuedPlayer(id=name, user_id=f"user-{name}")
                for name in ("alpha", "beta")
            }
            room.websockets = {name: RecordingSocket() for name in room.queued}
            room.queue_deadline = clock.now

            async def hold_initial_loop():
                pass

            with monkeypatch.context() as startup:
                startup.setattr(room, "_game_loop", hold_initial_loop)
                await room._start()
                await room.game_task
                await asyncio.gather(*room._snapshot_sends.values())
            assert room.state == "running"
            bots = [snake for snake in room.snakes.values() if snake.is_bot]
            assert len(bots) == bot_count
            for index, bot in enumerate(bots):
                bot.x, bot.y, bot.angle = 1300 + index * 250, 900, 0
                bot.body = [(bot.x - distance, bot.y) for distance in range(60, -1, -5)]
            clock.now += game.BODY_COLLISION_GRACE_SECONDS + 1
            settle = AsyncMock(wraps=room._settle_round)
            monkeypatch.setattr(room, "_settle_round", settle)
            return room, bots, clock, settle

        yield database, start
    engine.dispose()


def aim_humans_at_each_other(room):
    alpha, beta = room.snakes["alpha"], room.snakes["beta"]
    alpha.x, alpha.y, alpha.angle = 500, 500, 0
    alpha.body = [(x, 500) for x in range(450, 501, 5)]
    beta.x, beta.y, beta.angle = 540, 500, math.pi
    beta.body = [(x, 500) for x in range(590, 539, -5)]


async def test_last_bot_wins_when_two_humans_eliminate_each_other_without_wallet_payout(mixed_room):
    database, start = mixed_room
    room, (bot,), _, settle = await start()
    aim_humans_at_each_other(room)
    bot.round_score_micros = 5_000
    bot.collected_stars = 8

    await asyncio.wait_for(room._game_loop(), 1)

    assert room.state == "complete"
    assert room.collection_deadline is None
    settle.assert_awaited_once()
    assert settle.call_args.args[1] is None
    for pid, socket in room.websockets.items():
        result = await socket.event("round_complete")
        end = await socket.event("round.end")
        assert result["end_reason"] == end["end_reason"] == "last_survivor"
        assert result["winner_id"] == end["winner_id"] == bot.id
        assert result["winner_is_bot"] is end["winner_is_bot"] is True
        assert result["settlement"] == end["settlement"] == {
            "bounty_pool_micros": 15_000, "bonus_bounty_pool_micros": 0,
            "player_payouts_micros": 0, "bonus_player_payouts_micros": 0,
            "returned_to_fund_micros": 15_000, "bonus_returned_to_fund_micros": 0,
        }
        assert result["top_three"][0] == end["leaderboard"][0]
        assert [entry["participant_id"] for entry in result["top_three"] if entry["is_winner"]] == [bot.id]
        first = result["top_three"][0]
        assert (first["rank"], first["earnings_micros"], first["is_bot"]) == (1, 0, True)
        assert result["player"]["participant_id"] == pid
        assert not result["player"]["is_winner"]
        assert result["player"]["earnings_micros"] == 0

    assert {(kill.killer_participant_id, kill.victim_participant_id) for kill in database.scalars(select(Kill))} == {
        ("alpha", "beta"), ("beta", "alpha"),
    }
    recorded_bot = database.get(Participant, bot.id)
    assert recorded_bot.state == "survived"
    assert recorded_bot.user_id is None and recorded_bot.earnings_micros == 0
    assert [wallet.balance_micros for wallet in database.scalars(select(Wallet).order_by(Wallet.user_id))] == [40_000, 40_000]
    assert not list(database.scalars(select(LedgerEntry).where(LedgerEntry.kind.in_(("round_winner_payout", "round_cashout")))))
    assert database.scalar(select(LedgerEntry.amount_micros).where(LedgerEntry.kind == "round_fund")) == 15_000


async def test_human_elimination_leaves_round_running_with_human_and_bot(mixed_room):
    database, start = mixed_room
    room, (bot,), _, settle = await start()
    winner, victim = room.snakes["alpha"], room.snakes["beta"]
    winner.x, winner.y, winner.angle = 550, 500, 0
    winner.body = [(x, 500) for x in range(400, 551, 5)]
    victim.x, victim.y, victim.angle = 420, 469, math.pi / 2
    victim.body = [(420, y) for y in range(419, 470, 5)]
    socket = room.websockets[winner.id]
    loop = asyncio.create_task(room._game_loop())
    try:
        await socket.event("elimination", killer_id=winner.id, victim_id=victim.id)
        frame = await socket.event("snapshot", human_players=1, bot_players=1)
        assert frame["alive_players"] == 2
        assert frame["collection_remaining_seconds"] is None
        assert room.state == "running"
        assert room.collection_deadline is None
        assert winner.alive and bot.alive and not victim.alive
        assert all(message["type"] not in ("round_complete", "error") for message in socket.messages)
        assert database.get(Round, room.round_id).state == "running"
        settle.assert_not_awaited()
    finally:
        loop.cancel()
        await asyncio.gather(loop, return_exceptions=True)


@pytest.mark.parametrize(("bot_count", "eliminate_bots", "time_expired", "expected_reason"), [
    (2, False, False, "no_human_survivor"),
    (1, True, False, "no_survivor"),
    (1, False, True, "time_limit"),
    (2, False, True, "time_limit"),
])
async def test_no_fake_winner_in_other_end_conditions(mixed_room, bot_count, eliminate_bots, time_expired, expected_reason):
    _, start = mixed_room
    room, bots, clock, settle = await start(bot_count)
    aim_humans_at_each_other(room)
    await room._simulate(.05)
    if eliminate_bots:
        for bot in bots:
            await room._eliminate(bot, None, reason="wall")
    if time_expired:
        clock.now = room.started_at + room.duration

    await asyncio.wait_for(room._game_loop(), 1)

    result = await room.websockets["alpha"].event("round_complete")
    assert result["end_reason"] == expected_reason
    assert result["winner_id"] is None and result["winner_is_bot"] is False
    assert result["settlement"]["bounty_pool_micros"] == 5_000 * (2 + bot_count)
    assert result["settlement"]["player_payouts_micros"] == 0
    assert result["settlement"]["returned_to_fund_micros"] == result["settlement"]["bounty_pool_micros"]
    assert not any(entry["is_winner"] for entry in result["top_three"])
    assert room.collection_deadline is None
    settle.assert_awaited_once()
    assert settle.call_args.args[1] is None


async def test_last_human_still_gets_the_collection_window_and_earned_cash(mixed_room):
    database, start = mixed_room
    room, (bot,), clock, settle = await start()
    winner, victim = room.snakes["alpha"], room.snakes["beta"]
    await room._eliminate(victim, winner, reason="snake")
    await room._eliminate(bot, winner, reason="snake")
    assert not room._last_survivor_ends_round(clock.now)
    assert room.collection_survivor_id == winner.id
    assert room.collection_deadline == clock.now + game.LAST_SURVIVOR_COLLECTION_SECONDS
    pickup = next(iter(room.pickups.values()))
    winner.x, winner.y = pickup.x, pickup.y
    room._collect_pickups(winner)
    collected = winner.round_score_micros
    assert collected > 0

    clock.now = room.collection_deadline - .01
    assert not room._last_survivor_ends_round(clock.now)
    settle.assert_not_awaited()
    clock.now = room.collection_deadline
    await asyncio.wait_for(room._game_loop(), 1)

    result = await room.websockets[winner.id].event("round_complete")
    assert result["end_reason"] == "last_survivor"
    assert result["winner_id"] == winner.id and result["winner_is_bot"] is False
    assert result["player"]["is_winner"] is True
    assert result["player"]["earnings_micros"] == collected
    assert result["settlement"] == {
        "bounty_pool_micros": 15_000, "bonus_bounty_pool_micros": 0,
        "player_payouts_micros": collected, "bonus_player_payouts_micros": 0,
        "returned_to_fund_micros": 15_000 - collected, "bonus_returned_to_fund_micros": 0,
    }
    settle.assert_awaited_once()
    assert settle.call_args.args[1] == winner.id
    assert database.get(Wallet, winner.user_id).balance_micros == 40_000 + collected


async def test_round_receipt_includes_prior_cashout_and_fractional_final_winnings(mixed_room):
    database, start = mixed_room
    room, (bot,), clock, _ = await start()
    early, winner = room.snakes["alpha"], room.snakes["beta"]
    await room._eliminate(bot, early, reason="snake")
    stars = tuple(room.pickups.values())
    for index, star in enumerate(stars):
        star.x, star.y = 250 + 100 * index, 500
    for star in stars[:-1]:
        early.x, early.y = star.x, star.y
        room._collect_pickups(early)
    winner.x, winner.y = stars[-1].x, stars[-1].y
    room._collect_pickups(winner)
    assert early.round_score_micros == 4_375
    assert winner.round_score_micros == 625

    await room.request_cashout(early.id, "fractional-cashout")
    clock.now += game.CASHOUT_SECONDS
    await room._complete_cashouts(clock.now)
    assert early.cashed_out and early.earnings_micros == 4_375
    await room.finish()

    result = await room.websockets[winner.id].event("round_complete")
    assert result["player"]["earnings_micros"] == 625
    assert result["settlement"] == {
        "bounty_pool_micros": 15_000, "bonus_bounty_pool_micros": 0,
        "player_payouts_micros": 5_000, "bonus_player_payouts_micros": 0,
        "returned_to_fund_micros": 10_000, "bonus_returned_to_fund_micros": 0,
    }
    assert database.get(Wallet, early.user_id).balance_micros == 44_375
    assert database.get(Wallet, winner.user_id).balance_micros == 40_625
    assert not any(message["type"] == "round_complete" for message in room.websockets[early.id].messages)


async def test_legacy_round_receipt_preserves_cash_and_play_credit_without_including_other_activity():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine, expire_on_commit=False) as database:
            db = AsyncMock(spec=AsyncSession, wraps=database)
            database.add_all([
                Tier(cents=1, label_ar="مبتدئ"),
                Round(id="legacy", tier_cents=1, state="running", cash_star_rewards=False),
                Round(id="unrelated", tier_cents=1, state="complete", cash_star_rewards=False),
            ])
            for name, bonus in (("early", 6_000), ("other", 0)):
                database.add_all([
                    User(id=name, display_name=name, password_hash="fixture", referral_code=name),
                    Wallet(user_id=name, balance_micros=50_000, bonus_balance_micros=bonus, tickets_1=0),
                ])
            database.flush()
            early = await economy.reserve_entry(db, database.get(User, "early"), "legacy", 1, participant_id="early-seat")
            other = await economy.reserve_entry(db, database.get(User, "other"), "legacy", 1, participant_id="other-seat")
            await economy.settle_cashout(db, early.id, 3_001, 4, 0, 0, bonus_round_score_micros=1_501)
            await economy.settle_round_survivor(db, other.id, 0, 0, 0, 0, payout=False)
            assert await economy.settle_round_fund(db, "legacy") == 6_999
            database.add_all([
                LedgerEntry(kind="round_fund", round_id="unrelated", amount_micros=999_999,
                            idempotency_key="round-fund:unrelated"),
                LedgerEntry(kind="admin_wallet_adjustment", round_id="legacy", user_id="early", amount_micros=999_999,
                            idempotency_key="unrelated-wallet-adjustment"),
            ])
            room = game.GameRoom("legacy", 1, cash_star_rewards=False)
            assert await room._round_settlement_summary(db) == {
                "bounty_pool_micros": 10_000, "bonus_bounty_pool_micros": 3_000,
                "player_payouts_micros": 3_001, "bonus_player_payouts_micros": 1_501,
                "returned_to_fund_micros": 6_999, "bonus_returned_to_fund_micros": 1_499,
            }
    finally:
        engine.dispose()
