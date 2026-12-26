"""Mixed-room formation, authority and banking through the real game/economy paths."""

import asyncio
import json
import math
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app import economy, game
from app.config import Settings, configured_bot_fill
from app.database import Base
from app.models import AppSetting, Kill, LedgerEntry, Participant, Round, Tier, User, Wallet


class Socket:
    def __init__(self):
        self.messages = []
        self.closed = None

    async def send_json(self, message):
        self.messages.append(message)

    async def send_text(self, message):
        self.messages.append(json.loads(message))

    async def close(self, code):
        self.closed = code


@pytest.fixture
async def pilot(monkeypatch):
    clock = SimpleNamespace(now=100.0)
    settings = Settings(_env_file=None, live_payments_enabled=True)
    monkeypatch.setattr(game, "get_settings", lambda: settings)
    monkeypatch.setattr(economy, "get_settings", lambda: settings)
    monkeypatch.setattr(game, "time", SimpleNamespace(monotonic=lambda: clock.now, time=lambda: clock.now))
    monkeypatch.setattr(game.GameRoom, "_sync_hourly_coins", lambda _: None)

    async def hold_simulation(_):
        pass

    monkeypatch.setattr(game.GameRoom, "_game_loop", hold_simulation)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    rooms = []
    with Session(engine, expire_on_commit=False) as database:
        db = AsyncMock(spec=AsyncSession, wraps=database)
        database.add_all([Tier(cents=1, label_ar="مبتدئ"), Tier(cents=10, label_ar="عادي")])
        database.commit()

        async def transaction(callback):
            try:
                result = await callback(db)
                database.commit()
                return result
            except Exception:
                database.rollback()
                raise

        monkeypatch.setattr(game, "run_transaction", transaction)

        def player(identity, *, tickets=1, cash=0, funded=False):
            user = User(id=identity, display_name=identity, password_hash="fixture", referral_code=identity,
                        has_funded=funded)
            wallet = Wallet(user_id=identity, tickets_1=tickets, tickets_10=int(funded), balance_micros=cash)
            database.add_all([user, wallet])
            database.commit()
            return user, wallet

        def room(minimum=5, *, tier=1, enabled=True):
            result = game.GameRoom(str(uuid4()), tier, minimum, bot_fill_enabled=enabled)
            rooms.append(result)
            return result

        async def join(room, user):
            entrant = game.QueuedPlayer(f"p-{user.id}", user.id)
            await room.enqueue(Socket(), entrant)
            return entrant.id

        async def start(room):
            clock.now = room.queue_deadline or clock.now
            await room._start()
            if room.game_task:
                await room.game_task
            await asyncio.gather(*room._snapshot_sends.values())

        yield SimpleNamespace(database=database, db=db, clock=clock, settings=settings,
                              player=player, room=room, join=join, start=start)
        tasks = [task for room in rooms for task in (
            room.queue_task, room.game_task, *room.disconnect_tasks.values(), *room._snapshot_sends.values(),
            *(delivery.task for delivery in room._event_deliveries.values()),
        ) if task and not task.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    engine.dispose()


async def test_first_human_starts_fixed_timer_and_empty_queue_never_charges(pilot):
    room = pilot.room()
    first, _ = pilot.player("first")
    second, _ = pilot.player("second")
    one = await pilot.join(room, first)
    assert room.queue_deadline == 115
    pilot.clock.now = 103
    two = await pilot.join(room, second)
    assert room.queue_deadline == 115
    await room.cancel(one)
    assert room.queue_deadline == 115
    await room._start()
    assert room.state == "waiting" and not room.snakes
    await room.cancel(two)
    assert room.state == "cancelled" and room.queue_deadline is None
    assert pilot.database.scalar(select(func.count(Round.id))) == 0
    assert pilot.database.scalar(select(func.count(LedgerEntry.id))) == 0


@pytest.mark.parametrize("minimum,humans,bots", [(2, 1, 1), (5, 1, 4), (5, 3, 2), (5, 5, 0), (2, 3, 0)])
async def test_fill_uses_admin_minimum_and_actual_eligible_humans(pilot, minimum, humans, bots):
    room = pilot.room(minimum)
    identities = []
    for index in range(humans):
        user, wallet = pilot.player(f"user{index}")
        identities.append((await pilot.join(room, user), wallet))
    await pilot.start(room)
    assert room.state == "running"
    assert room.capacity == 30
    assert sum(snake.is_bot for snake in room.snakes.values()) == bots
    assert len(room.snakes) == humans + bots
    seats = pilot.database.scalars(select(Participant).where(Participant.is_bot.is_(True))).all()
    assert len(seats) == bots and all(seat.user_id is None and seat.bounty_micros == 5_000 for seat in seats)
    assert pilot.database.scalar(select(func.count(User.id))) == humans
    assert pilot.database.scalar(select(func.count(Wallet.user_id))) == humans
    sponsorship = pilot.database.scalars(select(LedgerEntry).where(LedgerEntry.kind == "bot_bounty_funding")).all()
    assert len(sponsorship) == bots and sum(row.amount_micros for row in sponsorship) == -5_000 * bots
    for pid, wallet in identities:
        assert wallet.tickets_1 == 0 and wallet.balance_micros == 0
        event = next(msg for msg in room.websockets[pid].messages if msg["type"] == "match.start")
        assert (event["players"], event["human_players"], event["bot_players"]) == (humans + bots, humans, bots)
    await room._start()
    assert pilot.database.scalar(select(func.count(Participant.id))) == humans + bots


async def test_revalidation_replaces_only_the_rejected_human_with_an_extra_bot(pilot):
    room = pilot.room()
    good, _ = pilot.player("good")
    bad, wallet = pilot.player("bad")
    good_pid = await pilot.join(room, good)
    bad_pid = await pilot.join(room, bad)
    bad_socket = room.websockets[bad_pid]
    wallet.tickets_1 = 0
    pilot.database.commit()
    await pilot.start(room)
    assert room.state == "running" and len(room.snakes) == 5
    assert good_pid in room.snakes and bad_pid not in room.snakes
    assert sum(snake.is_bot for snake in room.snakes.values()) == 4
    assert pilot.database.get(Participant, bad_pid) is None
    assert bad_socket.closed == 4409


async def test_ineligible_sole_human_rolls_back_round_and_sponsorship(pilot):
    room = pilot.room()
    user, wallet = pilot.player("empty")
    await pilot.join(room, user)
    wallet.tickets_1 = 0
    pilot.database.commit()
    await pilot.start(room)
    assert room.state == "cancelled" and not room.snakes
    assert pilot.database.scalar(select(func.count(Round.id))) == 0
    assert pilot.database.scalar(select(func.count(Participant.id))) == 0
    assert pilot.database.scalar(select(func.count(LedgerEntry.id))) == 0


@pytest.mark.parametrize("tier,enabled", [(10, True), (1, False)])
async def test_higher_tiers_and_disabled_pilot_still_wait_for_humans(pilot, tier, enabled):
    room = pilot.room(5, tier=tier, enabled=enabled)
    user, _ = pilot.player("waiting", funded=True)
    await pilot.join(room, user)
    assert room.bot_fill_enabled is False and room.queue_deadline is None
    await room._start()
    assert not room.snakes and pilot.database.scalar(select(func.count(LedgerEntry.id))) == 0


async def test_mixed_round_human_banks_bot_stars_as_cash_after_last_survivor_window(pilot):
    room = pilot.room(2)
    user, wallet = pilot.player("winner")
    pid = await pilot.join(room, user)
    await pilot.start(room)
    human = room.snakes[pid]
    bot = next(s for s in room.snakes.values() if s.is_bot)
    assert not room._last_survivor_ends_round(pilot.clock.now)
    assert room.collection_deadline is None
    await room._eliminate(bot, human, reason="snake")
    assert pilot.database.scalar(select(func.count(Kill.id))) == 1
    for pickup in tuple(room.pickups.values()):
        human.x, human.y = pickup.x, pickup.y
        room._collect_pickups(human)
    assert human.round_score_micros == 5_000 and human.bonus_round_score_micros == 0
    assert not room._last_survivor_ends_round(pilot.clock.now)
    assert room.collection_deadline == pilot.clock.now + 10
    pilot.clock.now += 10
    assert room._last_survivor_ends_round(pilot.clock.now)
    await room.finish()
    assert wallet.balance_micros == 5_000 and wallet.bonus_balance_micros == 0
    assert pilot.database.get(Participant, bot.id).earnings_micros == 0
    assert sum(entry.amount_micros for entry in pilot.database.scalars(select(LedgerEntry)).all()) == 0
    platform = sum(entry.amount_micros for entry in pilot.database.scalars(select(LedgerEntry).where(LedgerEntry.user_id.is_(None))))
    assert platform == -5_000


async def test_only_bot_remaining_ends_without_survivor_window_or_wallet(pilot):
    room = pilot.room(2)
    user, wallet = pilot.player("loser")
    pid = await pilot.join(room, user)
    await pilot.start(room)
    human = room.snakes[pid]
    bot = next(s for s in room.snakes.values() if s.is_bot)
    await room._eliminate(human, bot, reason="snake")
    assert room._last_survivor_ends_round(pilot.clock.now)
    assert room.collection_deadline is None
    await room.finish()
    assert wallet.balance_micros == 0
    assert pilot.database.get(Participant, bot.id).state == "survived"
    assert pilot.database.get(Participant, bot.id).earnings_micros == 0
    assert pilot.database.scalar(select(func.count(Wallet.user_id))) == 1
    assert sum(entry.amount_micros for entry in pilot.database.scalars(select(LedgerEntry))) == 0


async def test_bot_cashout_locks_controls_exits_with_zero_score_and_does_not_double_credit_fund(pilot):
    room = pilot.room(2)
    user, wallet = pilot.player("observer")
    pid = await pilot.join(room, user)
    await pilot.start(room)
    bot = next(s for s in room.snakes.values() if s.is_bot)
    bot.round_score_micros = 5_000
    pilot.clock.now += 6
    await room.request_cashout(bot.id, "bot-request")
    old_angle = bot.angle
    room.input(bot.id, old_angle + 1, 99)
    assert bot.angle == old_angle
    with pytest.raises(HTTPException):
        await room.activate_power(bot.id, "speed", str(uuid4()), held=True)
    snapshot = next(s for s in room.snapshot(6)["snakes"] if s["id"] == bot.id)
    assert snapshot["cashout_remaining_seconds"] == 5
    pilot.clock.now += 5
    await room._complete_cashouts(pilot.clock.now)
    assert not bot.alive and bot.cashed_out and bot.cashout_deadline is None
    assert bot.earnings_micros == bot.round_score_micros == 0
    assert pilot.database.get(Participant, bot.id).state == "cashed_out"
    assert not list(pilot.database.scalars(select(LedgerEntry).where(LedgerEntry.kind == "round_fund")))
    assert not room._last_survivor_ends_round(pilot.clock.now)
    assert room.collection_survivor_id == pid
    await room.finish()
    assert wallet.balance_micros == 0
    assert sum(entry.amount_micros for entry in pilot.database.scalars(select(LedgerEntry))) == 0


async def test_crash_on_bot_cashout_completion_tick_drops_value_before_exit(pilot):
    room = pilot.room(2)
    user, _ = pilot.player("watcher")
    await pilot.join(room, user)
    await pilot.start(room)
    room._bot_controllers.clear()
    bot = next(s for s in room.snakes.values() if s.is_bot)
    bot.round_score_micros = 2_500
    pilot.clock.now += 6
    await room.request_cashout(bot.id, "collision-test")
    bot.x, bot.y, bot.angle = 10.1, 300, math.pi
    bot.body = [(bot.x, bot.y)]
    pilot.clock.now += 5
    await room._simulate(.05)
    await room._complete_cashouts(pilot.clock.now)
    assert not bot.alive and not bot.cashed_out
    assert bot.death_reason == "wall" and bot.round_score_micros == 0
    assert sum(p.value_micros for p in room.pickups.values()) == 7_500
    assert pilot.database.get(Participant, bot.id).state == "eliminated"


def test_pickup_winner_is_nearest_and_order_independent_and_coins_are_for_humans():
    def collect(reverse, tie=False):
        room = game.GameRoom("pickup-room", 1)
        human = room._new_snake("human", "Human", "u")
        bot = room._new_snake("bot", "آلي", None)
        bot.is_bot = True
        human.x, human.y = (112 if tie else 115), 100
        bot.x, bot.y = 88, 100
        ordered = [human, bot] if reverse else [bot, human]
        room.snakes = {snake.id: snake for snake in ordered}
        room.pickups["star"] = game.Pickup("star", "star", 100, 100, 5_000)
        room.pickups["coin"] = game.Pickup("coin", "snk_coin", 100, 100, 30_000)
        room._collect_contested_pickups(100)
        assert bot.collected_snk_coins == 0 and human.collected_snk_coins == 1
        assert sum(s.round_score_micros for s in ordered) == 5_000
        return next(s.id for s in ordered if s.round_score_micros)
    assert collect(False) == collect(True) == "bot"
    assert collect(False, True) == collect(True, True)


def test_malformed_pilot_values_fail_closed(monkeypatch):
    monkeypatch.setattr("app.config.get_settings", lambda: SimpleNamespace(bot_fill_enabled=True))
    assert configured_bot_fill(None) is True
    assert configured_bot_fill({}) is True
    for value in (False, None, 1, "true", "false", []):
        assert configured_bot_fill({"bot_fill_enabled": value}) is False
    assert configured_bot_fill({"bot_fill_enabled": True}) is True
