import asyncio
import json
import math
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app import economy, game
from app.config import Settings
from app.database import Base
from app.game import GameRoom, QueuedPlayer
from app.models import Kill, LedgerEntry, Participant, Round, Tier, User, Wallet


class Socket:
    def __init__(self):
        self.messages = []
        self.changed = asyncio.Event()
        self.closed = None

    async def send_json(self, message):
        self.messages.append(message)
        self.changed.set()

    async def send_text(self, message):
        await self.send_json(json.loads(message))

    async def close(self, code):
        self.closed = code

    async def wait_for_event(self, message_type, **fields):
        async with asyncio.timeout(1):
            while True:
                self.changed.clear()
                for message in reversed(self.messages):
                    if message["type"] == message_type and all(message.get(key) == value for key, value in fields.items()):
                        return message
                await self.changed.wait()


def room_settings(monkeypatch, capacity):
    settings = Settings(round_capacity=capacity, matchmaking_seconds=10)
    monkeypatch.setattr("app.game.get_settings", lambda: settings)


def test_round_capacity_defaults_to_thirty_with_two_player_override(monkeypatch):
    monkeypatch.delenv("ROUND_CAPACITY", raising=False)
    assert Settings(_env_file=None).round_capacity == 30
    monkeypatch.setenv("ROUND_CAPACITY", "2")
    assert Settings(_env_file=None).round_capacity == 2


async def test_countdown_waits_for_minimum_and_resets_after_cancellation(monkeypatch):
    async def unexpected_reservation(*args):
        raise AssertionError("Waiting or cancelling must not charge an entry")

    monkeypatch.setattr("app.game.run_transaction", unexpected_reservation)
    room_settings(monkeypatch, 4)
    room = GameRoom("round", 50, minimum=3)
    first, second, third = Socket(), Socket(), Socket()
    assert await room.enqueue(first, QueuedPlayer("p1", "u1"))
    assert await room.enqueue(second, QueuedPlayer("p2", "u2"))
    await first.wait_for_event("queue.status", players=2, minimum=3, starts_in=None, participant_id="p1")
    assert room.queue_deadline is None
    assert await room.enqueue(third, QueuedPlayer("p3", "u3"))
    active = await first.wait_for_event("queue.status", players=3, minimum=3)
    assert 0 < active["starts_in"] <= 10
    first_deadline = room.queue_deadline
    assert await room.cancel("p2")
    await second.wait_for_event("queue.cancelled")
    await first.wait_for_event("queue.status", players=2, starts_in=None)
    assert room.queue_deadline is None
    assert await room.enqueue(second, QueuedPlayer("p2", "u2"))
    assert room.queue_deadline > first_deadline
    assert await room.cancel("p2")
    assert await room.cancel("p3")
    assert await room.cancel("p1")
    await asyncio.wait_for(room.queue_task, 1)
    assert room.state == "cancelled"
    assert not room.snakes


@pytest.mark.parametrize("capacity", (2, 30))
async def test_round_uses_stable_player_id_and_authoritative_results(monkeypatch, capacity):
    design = {"kind": "flag", "country": "TR"}
    entrants = min(capacity, 5)

    async def start_reservation(callback):
        profile = SimpleNamespace(primary_color="#c01065", secondary_color="#c0f0a0", pattern="stars", design=design)
        return [
            (SimpleNamespace(id=f"p{index}", user_id=f"u{index}", display_name=f"Player {index}",
                             bounty_micros=250_000, bonus_bounty_micros=100_000 * (index == 1)),
             profile if index == 1 else None, 1_000_000, 30_000 * index)
            for index in range(1, entrants + 1)
        ], {}, 60

    async def hold_simulation(room):
        return

    monkeypatch.setattr("app.game.run_transaction", start_reservation)
    monkeypatch.setattr(GameRoom, "_game_loop", hold_simulation)
    room_settings(monkeypatch, capacity)
    room = GameRoom("round", 50, cash_star_rewards=False)
    for index in range(1, entrants + 1):
        assert await room.enqueue(Socket(), QueuedPlayer(f"p{index}", f"u{index}"))
    socket = room.websockets["p1"]
    room.queue_deadline = 0
    room.queue_changed.set()
    start = await socket.wait_for_event("match.start", human_players=entrants, participant_id="p1")
    assert start["players"] == entrants
    assert (start["arena_width"], start["arena_height"]) == (2380, 1360)
    assert start["duration"] == 60
    assert start["body_collision_grace_seconds"] == 5
    assert start["cashout_duration_seconds"] == 5
    assert start["cash_star_rewards"] is False
    assert start["power_prices_micros"] == {"magnet": 250_000, "speed": 50_000, "camera": 500_000}
    assert start["balance_micros"] == 1_000_000
    assert start["bonus_balance_micros"] == 30_000
    assert start["snake_designs"] == {"p1": design}
    initial_snapshot = await socket.wait_for_event("snapshot")
    assert initial_snapshot["remaining_seconds"] == 60
    assert "snake_designs" not in initial_snapshot
    assert all("design" not in snake for snake in initial_snapshot["snakes"])
    assert len(initial_snapshot["snakes"]) == entrants
    assert not any(snake["is_bot"] for snake in initial_snapshot["snakes"])
    player_snapshot = next(snake for snake in initial_snapshot["snakes"] if snake["id"] == "p1")
    assert player_snapshot["bounty_micros"] == 250_000
    assert player_snapshot["bonus_bounty_micros"] == 100_000
    await asyncio.wait_for(room.queue_task, 1)
    assert room.snakes["p1"].bounty_micros == 250_000
    assert (room.snakes["p1"].color, room.snakes["p1"].accent, room.snakes["p1"].pattern) == ("#c01065", "#c0f0a0", "stars")
    room.snakes["p1"].round_score_micros = 200_000
    room.snakes["p1"].bonus_round_score_micros = 97_200
    room.snakes["p1"].kills = 2
    settled = []

    async def capture_settlement(callback):
        settled.append(callback)
        return 0, {}

    monkeypatch.setattr("app.game.run_transaction", capture_settlement)
    await room.finish(time_expired=True)
    await room.finish()
    result = await socket.wait_for_event("round_complete")
    assert len(settled) == 1
    assert result["end_reason"] == "time_limit"
    assert result["winner_id"] is None
    assert len(result["top_three"]) == min(capacity, 3)
    assert result["player"] == result["top_three"][0]
    assert result["player"]["participant_id"] == "p1"
    assert result["player"]["rank"] == 1
    assert result["player"]["earnings_micros"] == 0
    assert result["player"]["bonus_earnings_micros"] == 0
    assert result["player"]["bonus_round_score_micros"] == 97_200
    assert "refunded_bounty_micros" not in result["player"]
    assert result["player"]["segments"] == 28


async def test_two_human_players_start_without_waiting_or_adding_bots(monkeypatch):
    async def start_reservation(callback):
        return [
            (SimpleNamespace(id=f"p{number}", user_id=f"u{number}", display_name=f"Player {number}",
                             bounty_micros=5_000, bonus_bounty_micros=5_000), None, number * 100_000, 0)
            for number in (1, 2)
        ], {}, 60

    async def hold_simulation(room):
        return

    monkeypatch.setattr("app.game.run_transaction", start_reservation)
    monkeypatch.setattr(GameRoom, "_game_loop", hold_simulation)
    room_settings(monkeypatch, 2)
    room = GameRoom("round", 1)
    first, second = Socket(), Socket()
    assert await room.enqueue(first, QueuedPlayer("p1", "u1"))
    assert await room.enqueue(second, QueuedPlayer("p2", "u2"))
    await first.wait_for_event("queue.status", capacity=2, players=2)
    await first.wait_for_event("match.start", human_players=2, players=2, participant_id="p1", balance_micros=100_000)
    await second.wait_for_event("match.start", human_players=2, players=2, participant_id="p2", balance_micros=200_000)
    await asyncio.wait_for(room.queue_task, 1)
    assert set(room.snakes) == {"p1", "p2"}


async def test_queue_returns_to_waiting_if_revalidation_loses_its_minimum(monkeypatch):
    async def start_reservation(callback):
        raise game.InsufficientEntrants({"p2": "الرصيد غير كافٍ"}, 60)

    monkeypatch.setattr("app.game.run_transaction", start_reservation)
    room_settings(monkeypatch, 2)
    room = GameRoom("round", 1)
    first, second = Socket(), Socket()
    assert await room.enqueue(first, QueuedPlayer("p1", "u1"))
    assert await room.enqueue(second, QueuedPlayer("p2", "u2"))
    await second.wait_for_event("error", code="entry_rejected")
    await first.wait_for_event("queue.status", players=1, minimum=2, starts_in=None)
    assert second.closed == 4409
    assert room.state == "waiting"
    assert room.queue_deadline is None
    assert not room.snakes
    assert await room.cancel("p1")
    await asyncio.wait_for(room.queue_task, 1)


async def test_queue_eligibility_counts_bonus_balance_and_preserves_funded_tier_gate(monkeypatch):
    wallet = SimpleNamespace(balance_micros=4_000, bonus_balance_micros=6_000)
    user = SimpleNamespace(has_funded=False)

    class Database:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def get(self, model, key):
            if model is game.Tier:
                return SimpleNamespace(enabled=True)
            if model is game.User:
                return user
            if model is game.Wallet:
                return wallet
            assert model is game.AppSetting
            return None

    monkeypatch.setattr(game, "SessionLocal", Database)
    await game.GameHub._check_eligibility("player", 1)
    wallet.bonus_balance_micros -= 1
    with pytest.raises(HTTPException) as rejection:
        await game.GameHub._check_eligibility("player", 1)
    assert rejection.value.status_code == 409
    wallet.bonus_balance_micros = 100_000
    with pytest.raises(HTTPException) as rejection:
        await game.GameHub._check_eligibility("player", 10)
    assert rejection.value.status_code == 403
    user.has_funded = True
    await game.GameHub._check_eligibility("player", 10)


async def test_snapshot_backpressure_stays_local_and_preserves_event_order():
    class SlowSocket(Socket):
        def __init__(self):
            super().__init__()
            self.started = asyncio.Event()
            self.ready = asyncio.Event()

        async def send_text(self, message):
            self.started.set()
            await self.ready.wait()
            await super().send_text(message)

    room = GameRoom("round", 1)
    slow, fast = SlowSocket(), Socket()
    room.websockets = {"slow": slow, "fast": fast}

    room._queue_snapshot(0)
    first_slow = room._snapshot_sends[slow]
    await asyncio.wait_for(slow.started.wait(), 1)
    await room._snapshot_sends[fast]
    room._queue_snapshot(1)
    await room._snapshot_sends[fast]

    assert room._snapshot_sends[slow] is first_slow
    assert len(fast.messages) == 2
    assert not slow.messages

    announcement = asyncio.create_task(room.broadcast({"type": "round_complete"}))
    await fast.wait_for_event("round_complete")
    assert not slow.messages
    slow.ready.set()
    await asyncio.wait_for(announcement, 1)
    assert [message["type"] for message in slow.messages] == ["snapshot", "round_complete"]


async def test_elimination_tick_delivers_its_snapshot_without_waiting_for_another_tick():
    room = GameRoom("round", 1)
    room.state = "running"
    socket = Socket()
    room.websockets = {"player": socket}

    room._queue_event(socket, {"type": "elimination", "victim_id": "victim"})
    delivery = room._event_deliveries[socket]
    room._queue_snapshot(1)
    await asyncio.wait_for(delivery.task, 1)

    assert [message["type"] for message in socket.messages] == ["elimination", "snapshot"]
    assert socket.messages[-1]["remaining"] == room.duration - 1
    assert not room._event_deliveries


async def test_busy_event_connection_keeps_only_the_latest_snapshot_and_does_not_delay_other_peers():
    class PausedEventSocket(Socket):
        def __init__(self):
            super().__init__()
            self.started = asyncio.Event()
            self.ready = asyncio.Event()

        async def send_json(self, message):
            if message["type"] == "elimination":
                self.started.set()
                await self.ready.wait()
            await super().send_json(message)

    room = GameRoom("round", 1)
    room.state = "running"
    slow, fast = PausedEventSocket(), Socket()
    room.websockets = {"slow": slow, "fast": fast}
    room._queue_event(slow, {"type": "elimination", "victim_id": "victim"})
    delivery = room._event_deliveries[slow]
    await asyncio.wait_for(slow.started.wait(), 1)
    for elapsed in (1, 2, 3):
        room._queue_snapshot(elapsed)
        await asyncio.wait_for(room._snapshot_sends[fast], 1)
    assert len(fast.messages) == 3
    assert not slow.messages
    slow.ready.set()
    await asyncio.wait_for(delivery.task, 1)

    assert [message["type"] for message in slow.messages] == ["elimination", "snapshot"]
    assert slow.messages[-1]["remaining"] == room.duration - 3
    assert not room._event_deliveries


async def test_terminal_result_drops_deferred_snapshots_even_during_a_snapshot_flood():
    class PausedEventSocket(Socket):
        def __init__(self):
            super().__init__()
            self.started = asyncio.Event()
            self.ready = asyncio.Event()

        async def send_json(self, message):
            if message["type"] == "elimination":
                self.started.set()
                await self.ready.wait()
            await super().send_json(message)

    room = GameRoom("round", 1)
    room.state = "running"
    socket = PausedEventSocket()
    room.websockets = {"player": socket}
    room._queue_event(socket, {"type": "elimination", "victim_id": "victim"})
    await asyncio.wait_for(socket.started.wait(), 1)
    room._queue_snapshot(1)
    terminal = asyncio.create_task(room._send(socket, {"type": "round_complete"}))
    await asyncio.sleep(0)
    for elapsed in range(2, 102):
        room._queue_snapshot(elapsed)
        await asyncio.sleep(0)
    socket.ready.set()
    await asyncio.wait_for(terminal, 1)

    assert [message["type"] for message in socket.messages] == ["elimination", "round_complete"]
    assert not room._event_deliveries
    assert not room._snapshot_sends


async def test_critical_event_during_one_deferred_snapshot_is_delivered_before_the_result():
    class PausedSnapshotSocket(Socket):
        def __init__(self):
            super().__init__()
            self.started = asyncio.Event()
            self.ready = asyncio.Event()

        async def send_text(self, message):
            self.started.set()
            await self.ready.wait()
            await super().send_text(message)

    room = GameRoom("round", 1)
    room.state = "running"
    socket = PausedSnapshotSocket()
    room.websockets = {"player": socket}
    room._queue_event(socket, {"type": "elimination", "victim_id": "first"})
    room._queue_snapshot(1)
    await asyncio.wait_for(socket.started.wait(), 1)
    room._queue_event(socket, {"type": "elimination", "victim_id": "second"})
    for elapsed in range(2, 22):
        room._queue_snapshot(elapsed)
    terminal = asyncio.create_task(room._send(socket, {"type": "round_complete"}))
    await asyncio.sleep(0)
    socket.ready.set()
    await asyncio.wait_for(terminal, 1)

    assert [message["type"] for message in socket.messages] == ["elimination", "snapshot", "elimination", "round_complete"]
    assert [message["victim_id"] for message in socket.messages if message["type"] == "elimination"] == ["first", "second"]
    assert not room._event_deliveries


async def test_disconnect_cancels_event_delivery_and_discards_its_deferred_snapshot():
    class PausedEventSocket(Socket):
        async def send_json(self, message):
            await asyncio.Event().wait()

    room = GameRoom("round", 1)
    room.state = "complete"
    socket = PausedEventSocket()
    room.websockets = {"player": socket}
    room._queue_event(socket, {"type": "elimination", "victim_id": "victim"})
    delivery = room._event_deliveries[socket]
    room._queue_snapshot(1)
    await room.disconnect("player")
    await asyncio.gather(delivery.task, return_exceptions=True)

    assert not socket.messages
    assert not room.websockets
    assert not room._event_deliveries
    assert not room._snapshot_sends


@pytest.fixture
def round_settlements(monkeypatch):
    round_row = SimpleNamespace(state="running")
    participants = {}
    drops, banked, survivor_settlements, fund_settlements = [], [], [], []
    drop_bonuses, survivor_bonuses = {}, {}

    class Database:
        async def get(self, model, key, *, with_for_update=False):
            if model is game.Round:
                assert with_for_update
                return round_row
            assert model is game.Participant
            return participants.setdefault(key, SimpleNamespace(kills=0))

    async def transaction(callback):
        return await callback(Database())

    async def record_star_drop(db, round_id, killer_id, victim_id, dropped_micros, *, bonus_dropped_micros=0):
        drops.append((killer_id, victim_id, dropped_micros))
        drop_bonuses[victim_id] = bonus_dropped_micros

    async def bank_round_progress(db, participant_id, score_micros, stars, coins):
        banked.append((participant_id, score_micros))

    async def settle_round_survivor(
        db, participant_id, score_micros, stars, coins, kills, *, payout, bonus_round_score_micros=0,
    ):
        survivor_settlements.append((participant_id, score_micros, payout))
        survivor_bonuses[participant_id] = bonus_round_score_micros
        return score_micros if payout else 0

    async def settle_round_fund(db, round_id):
        fund_settlements.append(round_id)
        return 0

    monkeypatch.setattr(game, "run_transaction", transaction)
    monkeypatch.setattr(game, "record_star_drop", record_star_drop)
    monkeypatch.setattr(game, "bank_round_progress", bank_round_progress)
    monkeypatch.setattr(game, "settle_round_survivor", settle_round_survivor)
    monkeypatch.setattr(game, "settle_round_fund", settle_round_fund)
    # These simulation-only fixtures stub financial settlement; the real
    # database receipt is verified by the bot/round economy integration tests.
    monkeypatch.setattr(game.GameRoom, "_round_settlement_summary", AsyncMock(return_value={}))
    monkeypatch.setattr(game.GameRoom, "_sync_hourly_coins", lambda room: None)
    return SimpleNamespace(
        row=round_row, participants=participants, drops=drops, banked=banked,
        survivors=survivor_settlements, fund=fund_settlements,
        drop_bonuses=drop_bonuses, survivor_bonuses=survivor_bonuses,
    )


async def test_crowded_round_keeps_steering_when_one_connection_stalls(round_settlements):
    class PausedSocket(Socket):
        def __init__(self):
            super().__init__()
            self.started = asyncio.Event()
            self.ready = asyncio.Event()

        async def send_text(self, message):
            self.started.set()
            await self.ready.wait()
            await super().send_text(message)

    room = GameRoom("round", 1)
    room.state = "running"
    room.started_at = game.time.monotonic()
    for index in range(30):
        pid = f"p{index}"
        room.snakes[pid] = room._new_snake(pid, pid, f"u{index}")
        room.websockets[pid] = Socket()
    for index in range(4):
        snake = room.snakes[f"p{index}"]
        snake.x, snake.y, snake.angle = 1, 150 + index * 75, math.pi
    slow = room.websockets["p29"] = PausedSocket()
    fast = room.websockets["p28"]

    room._queue_snapshot(0)
    await asyncio.wait_for(slow.started.wait(), 1)
    try:
        # A blocked snapshot must not hold up the simulation when deaths occur.
        await asyncio.wait_for(room._simulate(0.05, allow_body_collisions=False), 0.25)
        if delivery := room._event_deliveries.get(fast):
            await asyncio.wait_for(delivery.task, 1)
        assert fast.messages[-1]["victim_id"] == "p3"
        assert len(round_settlements.drops) == 4
        assert not slow.messages

        room.input("p28", math.pi / 2, 1)
        player = room.snakes["p28"]
        before = player.y
        await room._simulate(0.05, allow_body_collisions=False)
        assert player.y == pytest.approx(before + game.BASE_SPEED * 0.05)
        room._queue_snapshot(0.1)
        await asyncio.wait_for(room._snapshot_sends[fast], 1)
        assert fast.messages[-1]["alive_players"] == 26
        assert not slow.messages
    finally:
        slow.ready.set()
        await room.broadcast({"type": "round_complete"})
    assert [message["type"] for message in slow.messages] == [
        "snapshot", "elimination", "elimination", "elimination", "elimination", "round_complete",
    ]


async def test_last_survivor_ends_round_and_pays_only_collected_stars(monkeypatch, round_settlements):
    monkeypatch.setattr(game, "LAST_SURVIVOR_COLLECTION_SECONDS", 0)
    room = GameRoom("round", 50, cash_star_rewards=False)
    winner = room._new_snake("winner", "Winner", "u1")
    loser = room._new_snake("loser", "Loser", "u2")
    winner.x, winner.y, winner.angle = 250, 250, 0
    winner.round_score_micros = 18_000
    winner.bonus_round_score_micros = 6_000
    loser.x, loser.y, loser.angle = 1, 150, math.pi
    loser.round_score_micros = 12_000
    room.state = "running"
    room.started_at = game.time.monotonic()
    room.snakes = {snake.id: snake for snake in (winner, loser)}
    room.websockets = {"loser": Socket(), "winner": Socket()}

    await asyncio.wait_for(room._game_loop(), 1)

    assert room.state == round_settlements.row.state == "complete"
    loser_socket = room.websockets["loser"]
    assert [message["type"] for message in loser_socket.messages] == ["elimination", "round_complete", "round.end"]
    result = await loser_socket.wait_for_event("round_complete", end_reason="last_survivor", winner_id=winner.id)
    await loser_socket.wait_for_event("round.end", end_reason="last_survivor", winner_id=winner.id)
    assert result["top_three"][0]["participant_id"] == winner.id
    assert result["player"]["survived"] is False
    assert round_settlements.drops == [(None, loser.id, loser.bounty_micros + 12_000)]
    winner_result = await room.websockets["winner"].wait_for_event("round_complete")
    assert winner_result["player"]["earnings_micros"] == 18_000
    assert winner_result["player"]["bonus_earnings_micros"] == 6_000
    assert round_settlements.banked == [(loser.id, 0)]
    assert round_settlements.survivors == [(winner.id, 18_000, True)]
    assert round_settlements.survivor_bonuses == {winner.id: 6_000}
    assert round_settlements.fund == [room.round_id]


@pytest.mark.parametrize("cash_star_rewards", (False, True))
async def test_time_cap_forfeits_all_unsettled_values(round_settlements, cash_star_rewards):
    room = GameRoom("round", 50, cash_star_rewards=cash_star_rewards)
    room.state = "running"
    room.started_at = game.time.monotonic() - room.duration
    for pid in ("p1", "p2"):
        snake = room._new_snake(pid, pid, "u" + pid)
        snake.round_score_micros = 75_000
        snake.bonus_round_score_micros = 0 if cash_star_rewards else 65_000
        room.snakes[pid] = snake
        room.websockets[pid] = Socket()

    await asyncio.wait_for(room._game_loop(), 1)

    for socket in room.websockets.values():
        result = await socket.wait_for_event("round_complete", end_reason="time_limit", winner_id=None)
        assert result["player"]["earnings_micros"] == 0
        assert result["player"]["bonus_earnings_micros"] == 0
    assert round_settlements.survivors == [("p1", 0, False), ("p2", 0, False)]
    assert round_settlements.survivor_bonuses == {"p1": 0, "p2": 0}
    assert round_settlements.fund == [room.round_id]


async def test_simultaneous_collisions_eliminate_both_before_settling(monkeypatch, round_settlements):
    monkeypatch.setattr(game, "BODY_COLLISION_GRACE_SECONDS", 0)
    room = GameRoom("round", 1, cash_star_rewards=False)
    first = room._new_snake("p1", "First", "u1")
    second = room._new_snake("p2", "Second", "u2")
    first.x, first.y, first.angle = 150, 150, 0
    second.x, second.y, second.angle = 200, 200, 0
    first.round_score_micros, first.bonus_round_score_micros = 801, 311
    second.round_score_micros, second.bonus_round_score_micros = 701, 401
    second.bonus_bounty_micros = second.bounty_micros
    travel = game.BASE_SPEED / 20
    first.body = [(second.x + travel, second.y)] + [(first.x, first.y)] * 8
    second.body = [(first.x + travel, first.y)] + [(second.x, second.y)] * 8
    room.state = "running"
    room.started_at = game.time.monotonic()
    room.snakes = {snake.id: snake for snake in (first, second)}
    room.websockets = {snake.id: Socket() for snake in (first, second)}

    await asyncio.wait_for(room._game_loop(), 1)

    for socket in room.websockets.values():
        assert [message["type"] for message in socket.messages] == [
            "elimination", "elimination", "round_complete", "round.end",
        ]
        result = await socket.wait_for_event("round_complete", end_reason="no_survivor", winner_id=None)
        assert result["player"]["survived"] is False
        assert result["player"]["kills"] == 1
        assert result["player"]["bonus_round_score_micros"] == 0
    assert round_settlements.drops == [
        (second.id, first.id, first.bounty_micros + 801),
        (first.id, second.id, second.bounty_micros + 701),
    ]
    assert round_settlements.drop_bonuses == {first.id: 311, second.id: second.bounty_micros + 401}
    dropped_bonus = sum(pickup.bonus_value_micros for pickup in room.pickups.values())
    assert dropped_bonus == sum(round_settlements.drop_bonuses.values())
    assert round_settlements.banked == [(first.id, 0), (second.id, 0)]
    assert round_settlements.survivors == []
    assert round_settlements.fund == [room.round_id]
    assert [row.kills for row in round_settlements.participants.values()] == [1, 1]


@pytest.mark.parametrize("initial_bonus", (0, 3_319, 5_003))
async def test_drop_collection_and_redrop_preserve_cash_and_bonus_to_the_micro(monkeypatch, round_settlements, initial_bonus):
    monkeypatch.setattr(game.random, "uniform", lambda *_: 0)
    room = GameRoom("round", 1, cash_star_rewards=False)
    room.state = "running"
    first = room._new_snake("p1", "First", "u1")
    second = room._new_snake("p2", "Second", "u2")
    room.snakes = {first.id: first, second.id: second}
    first.bounty_micros = 5_003
    first.bonus_bounty_micros = initial_bonus
    first.body = [(100 + 50 * index, 100) for index in range(game.STAR_COUNT)]
    second.bounty_micros = 5_001
    second.bonus_bounty_micros = 2_000
    second.body = [(100 + 50 * index, 300) for index in range(game.STAR_COUNT)]

    await room._eliminate(first, second, reason="snake")
    stars = list(room.pickups.values())
    assert len(stars) == game.STAR_COUNT
    assert sum(star.value_micros for star in stars) == first.bounty_micros
    assert sum(star.bonus_value_micros for star in stars) == initial_bonus
    for star in stars:
        assert 0 <= star.bonus_value_micros <= star.value_micros
        assert abs(star.bonus_value_micros - star.value_micros * initial_bonus / first.bounty_micros) < 1

    picked_up = stars[1]
    second.x, second.y = picked_up.x, picked_up.y
    room._collect_pickups(second)
    frame = room.snapshot(0)
    assert picked_up.id not in room.pickups
    assert all(star["bonus_value_micros"] == room.pickups[star["id"]].bonus_value_micros for star in frame["pickups"])
    assert frame["snakes"][1]["round_score_micros"] == picked_up.value_micros
    assert frame["snakes"][1]["bonus_round_score_micros"] == picked_up.bonus_value_micros

    await room._eliminate(second, None, reason="wall")
    await room._eliminate(second, None, reason="wall")
    assert second.round_score_micros == second.bonus_round_score_micros == 0
    assert round_settlements.drop_bonuses == {first.id: initial_bonus, second.id: 2_000 + picked_up.bonus_value_micros}
    assert len(round_settlements.drops) == 2
    assert len(room.pickups) == 2 * game.STAR_COUNT - 1
    bonus = sum(star.bonus_value_micros for star in room.pickups.values())
    cash = sum(star.value_micros - star.bonus_value_micros for star in room.pickups.values())
    assert bonus == initial_bonus + second.bonus_bounty_micros
    assert cash == first.bounty_micros + second.bounty_micros - bonus


async def test_ticket_and_play_credit_stars_can_be_collected_redropped_and_withdrawn_as_cash(monkeypatch):
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(game, "time", SimpleNamespace(monotonic=lambda: clock.now, time=lambda: clock.now))
    monkeypatch.setattr(game.random, "uniform", lambda *_: 0)
    settings = Settings(round_capacity=4, live_payments_enabled=True, auto_withdrawals_enabled=False)
    monkeypatch.setattr(game, "get_settings", lambda: settings)
    monkeypatch.setattr(economy, "get_settings", lambda: settings)

    async def hold_simulation(room):
        return

    monkeypatch.setattr(GameRoom, "_game_loop", hold_simulation)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine, expire_on_commit=False) as database:
            db = AsyncMock(spec=AsyncSession, wraps=database)

            async def transaction(callback):
                result = await callback(db)
                database.commit()
                return result

            monkeypatch.setattr(game, "run_transaction", transaction)
            room = GameRoom("cash-round", 1)
            database.add(Tier(cents=1, label_ar="مبتدئ"))
            for identity, cash, bonus, tickets in (
                ("ticket", 0, 0, 1),
                ("credit", 0, 10_000, 0),
                ("collector", 4_990_000, 25_000, 1),
                ("opponent", 0, 0, 1),
            ):
                user = User(id=identity, display_name=identity, password_hash="test", referral_code=identity)
                database.add_all([user, Wallet(
                    user_id=identity, balance_micros=cash, bonus_balance_micros=bonus, tickets_1=tickets,
                )])
                room.queued[identity] = QueuedPlayer(identity, identity)
                room.websockets[identity] = Socket()
            database.commit()
            room.queue_deadline = 0
            await room._start()
            await room.game_task
            await asyncio.gather(*room._snapshot_sends.values())
            assert database.get(Round, room.round_id).cash_star_rewards
            start = await room.websockets["collector"].wait_for_event("match.start")
            assert start["cash_star_rewards"] is True
            ticket, credit, collector = (room.snakes[name] for name in ("ticket", "credit", "collector"))
            assert database.get(Participant, ticket.id).bonus_bounty_micros == 5_000
            assert database.get(Participant, credit.id).bonus_bounty_micros == 5_000
            assert all(snake["bonus_bounty_micros"] == 0 for snake in room.snapshot(0)["snakes"])
            assert database.get(Wallet, credit.user_id).bonus_balance_micros == 0
            ticket.body = [(100 + 50 * index, 100) for index in range(game.STAR_COUNT)]
            credit.body = [(100 + 50 * index, 300) for index in range(game.STAR_COUNT)]

            await room._eliminate(ticket, credit, reason="snake")
            first_star = next(iter(room.pickups.values()))
            credit.x, credit.y = first_star.x, first_star.y
            room._collect_pickups(credit)
            assert credit.round_score_micros == first_star.value_micros
            assert credit.bonus_round_score_micros == 0
            credit.x, credit.y = credit.body[-1]
            await room._eliminate(credit, collector, reason="snake")
            assert credit.round_score_micros == credit.earnings_micros == 0
            assert all(kill.bonus_bounty_micros == 0 for kill in database.scalars(select(Kill)))
            assert len(room.pickups) == 2 * game.STAR_COUNT - 1
            assert sum(pickup.value_micros for pickup in room.pickups.values()) == 10_000
            assert all(pickup["bonus_value_micros"] == 0 for pickup in room.snapshot(0)["pickups"])

            for pickup in tuple(room.pickups.values()):
                collector.x, collector.y = pickup.x, pickup.y
                room._collect_pickups(collector)
            assert not room.pickups
            assert collector.round_score_micros == 10_000
            assert collector.bonus_round_score_micros == 0
            clock.now += game.BODY_COLLISION_GRACE_SECONDS
            request_id = str(uuid4())
            await room.request_cashout(collector.id, request_id)
            clock.now += game.CASHOUT_SECONDS
            await room._complete_cashouts(clock.now)
            receipt = await room.websockets[collector.id].wait_for_event("cashout.complete")
            assert receipt["payout_micros"] == 10_000
            assert receipt["bonus_payout_micros"] == 0
            assert receipt["bonus_balance_micros"] == 25_000
            assert receipt["balance_micros"] == 5_000_000
            assert await room.request_cashout(collector.id, request_id) == receipt
            payout, = database.scalars(select(LedgerEntry).where(LedgerEntry.kind == "round_cashout"))
            assert (payout.amount_micros, payout.bonus_amount_micros) == (10_000, 0)

            # The arena payout qualifies for the same server-side withdrawal hold as deposited cash.
            user = database.get(User, collector.user_id)
            pending = await economy.create_withdrawal(
                db, user, 500, "coinpayments", destination="test-destination", request_key=str(uuid4()),
            )
            assert pending.status == "pending"
            assert database.get(Wallet, collector.user_id).locked_micros == 5_000_000
            assert database.get(Wallet, collector.user_id).bonus_balance_micros == 25_000
    finally:
        engine.dispose()


def test_new_round_normalizes_legacy_pickup_tags_to_cash():
    room = GameRoom("round", 1)
    player = room._new_snake("p1", "Player", "u1")
    room.pickups["old"] = game.Pickup("old", "star", player.x, player.y, 3_000, bonus_value_micros=2_001)

    assert room.snapshot(0)["pickups"][0]["bonus_value_micros"] == 0
    room._collect_pickups(player)
    assert player.round_score_micros == 3_000
    assert player.bonus_round_score_micros == 0


async def test_last_survivor_cannot_buy_power_during_final_tick(monkeypatch, round_settlements):
    monkeypatch.setattr(game, "LAST_SURVIVOR_COLLECTION_SECONDS", 0)
    room = GameRoom("round", 1)
    winner = room._new_snake("winner", "Winner", "u1")
    winner.x, winner.y, winner.angle = 250, 250, 0
    room.snakes[winner.id] = winner
    for pid in ("loser1", "loser2"):
        snake = room._new_snake(pid, pid, "u" + pid)
        snake.x, snake.y, snake.angle = 1, 150, math.pi
        room.snakes[pid] = snake
    purchase_blocked = []

    eliminate = room._eliminate

    async def settle(victim, killer, *, reason):
        await eliminate(victim, killer, reason=reason)
        if victim.id == "loser1":
            assert room.snakes["loser2"].alive
            with pytest.raises(HTTPException) as rejection:
                await room.activate_power(winner.id, "speed", str(uuid4()), held=False)
            assert rejection.value.status_code == 409
            purchase_blocked.append(True)

    monkeypatch.setattr(room, "_eliminate", settle)
    room.state = "running"
    room.started_at = game.time.monotonic()

    await asyncio.wait_for(room._game_loop(), 1)

    assert purchase_blocked == [True]
    assert room.state == "complete"
    assert round_settlements.survivors == [(winner.id, 0, True)]


@pytest.fixture
def cashout_room(monkeypatch, round_settlements):
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(game, "time", SimpleNamespace(monotonic=lambda: clock.now, time=lambda: clock.now))
    room = GameRoom("cashout-round", 50, cash_star_rewards=False)
    room.state = "running"
    room.started_at = clock.now
    player = room._new_snake("p1", "Player", "u1")
    opponent = room._new_snake("p2", "Opponent", "u2")
    player.x, player.y, player.angle = 240, 240, 0
    player.body = [(player.x, player.y)]
    opponent.x, opponent.y, opponent.angle = 400, 400, 0
    opponent.body = [(opponent.x, opponent.y)]
    room.snakes = {snake.id: snake for snake in (player, opponent)}
    room.websockets = {snake.id: Socket() for snake in (player, opponent)}
    player.round_score_micros = 70_000
    player.bonus_round_score_micros = 23_001
    player.bonus_bounty_micros = 101_000
    player.collected_stars = 3
    player.collected_snk_coins = 2
    return room, player, opponent, clock


async def test_cashout_locks_controls_and_pays_once_after_five_seconds(monkeypatch, round_settlements, cashout_room):
    room, player, opponent, clock = cashout_room
    payouts = []

    async def settle_cashout(db, participant_id, score, stars, coins, kills, *, bonus_round_score_micros):
        payouts.append((participant_id, score, bonus_round_score_micros, stars, coins, kills))
        return economy.CashoutReceipt(
            score, score, 1_000_000, 20_000, bonus_payout_micros=bonus_round_score_micros, bonus_balance_micros=80_000,
        )

    monkeypatch.setattr(game, "settle_cashout", settle_cashout)
    request_id = str(uuid4())
    assert room.snapshot(0)["opening_grace_remaining_seconds"] == 5
    assert room.snapshot(4.01)["opening_grace_remaining_seconds"] == 1
    assert not room.snapshot(4.01)["cashout_available"]
    with pytest.raises(HTTPException):
        await room.request_cashout(player.id, request_id)
    clock.now = room.started_at + room.duration - 5
    assert not room.snapshot(room.duration - 5)["cashout_available"]
    with pytest.raises(HTTPException):
        await room.request_cashout(player.id, request_id)
    clock.now = room.started_at + 5
    assert room.snapshot(5)["cashout_available"]
    assert room.snapshot(5)["opening_grace_remaining_seconds"] == 0
    with pytest.raises(HTTPException):
        await room.request_cashout(opponent.id, str(uuid4()))
    player.speed_active_until = player.magnet_active_until = 107.0
    player.held_speed_request_id = str(uuid4())
    player.camera_active = True
    started = await room.request_cashout(player.id, request_id)
    assert started["type"] == "cashout.started"
    assert started["remaining_seconds"] == 5
    player_snapshot = room.snapshot(5)["snakes"][0]
    assert player_snapshot["cashout_value_micros"] == player.round_score_micros
    assert player_snapshot["bonus_round_score_micros"] == player.bonus_round_score_micros
    assert player_snapshot["loot_value_micros"] == player.round_score_micros + player.bounty_micros
    assert player_snapshot["cashout_remaining_seconds"] == 5
    assert all(player_snapshot["powers"].values())
    room.release_power(player.id, "speed", player.held_speed_request_id)
    room.release_power(player.id, "camera", None)
    assert all(room.snapshot(5)["snakes"][0]["powers"].values())

    clock.now += 2
    assert (await room.request_cashout(player.id, request_id))["remaining_seconds"] == 3
    with pytest.raises(HTTPException):
        await room.request_cashout(player.id, str(uuid4()))
    with pytest.raises(HTTPException):
        await room.activate_power(player.id, "speed", str(uuid4()), held=False)
    room.input(player.id, math.pi / 2, 1)
    await room._simulate(1 / 20)
    assert player.x == 240 + game.BASE_SPEED / 20
    assert player.y == 240

    await room._eliminate(opponent, None, reason="wall")
    assert not room._last_survivor_ends_round()
    await room._complete_cashouts(109.999)
    assert not payouts
    assert player.alive

    clock.now = 110
    await asyncio.wait_for(room._game_loop(), 1)
    receipt = await room.websockets[player.id].wait_for_event("cashout.complete", request_id=request_id)
    assert receipt["player"]["cashed_out"]
    assert receipt["payout_micros"] == 70_000
    assert receipt["bonus_payout_micros"] == receipt["player"]["bonus_earnings_micros"] == 23_001
    assert receipt["bonus_balance_micros"] == 80_000
    assert await room.request_cashout(player.id, request_id) == receipt
    assert not player.alive
    assert payouts == [(player.id, 70_000, 23_001, 3, 2, 0)]
    assert round_settlements.drops == [(None, opponent.id, opponent.bounty_micros)]
    assert round_settlements.banked == [(opponent.id, 0)]
    assert round_settlements.survivors == []
    assert round_settlements.fund == [room.round_id]
    assert all(event["type"] != "round_complete" for event in room.websockets[player.id].messages)


@pytest.mark.parametrize("reason", ("wall", "snake"))
async def test_cashout_crash_on_payout_tick_drops_stars_and_loses_coins(monkeypatch, round_settlements, cashout_room, reason):
    monkeypatch.setattr(game, "LAST_SURVIVOR_COLLECTION_SECONDS", 0)
    room, player, opponent, clock = cashout_room
    clock.now += game.BODY_COLLISION_GRACE_SECONDS
    request_id = str(uuid4())
    await room.request_cashout(player.id, request_id)
    if reason == "wall":
        player.x = game.ARENA_WIDTH - game.WALL_MARGIN
    else:
        opponent.body = [(player.x + game.BASE_SPEED / 20, player.y)] + [(opponent.x, opponent.y)] * 8
    clock.now += game.CASHOUT_SECONDS

    async def unexpected_payout(*args):
        pytest.fail("A snake eliminated on the payout tick must receive no cash-out")

    monkeypatch.setattr(game, "settle_cashout", unexpected_payout)
    await asyncio.wait_for(room._game_loop(), 1)
    failed = await room.websockets[player.id].wait_for_event("cashout.failed", reason=reason, request_id=request_id)
    assert failed["payout_micros"] == failed["round_score_micros"] == 0
    assert failed["bonus_payout_micros"] == failed["bonus_round_score_micros"] == 0
    assert await room.request_cashout(player.id, request_id) == failed
    assert player.collected_snk_coins == 0
    assert round_settlements.drops == [(opponent.id if reason == "snake" else None, player.id, player.bounty_micros + 70_000)]
    assert round_settlements.drop_bonuses == {player.id: player.bonus_bounty_micros + 23_001}
    assert round_settlements.banked == [(player.id, 0)]
    assert round_settlements.survivors == [(opponent.id, 0, True)]
    assert sum(pickup.value_micros for pickup in room.pickups.values()) == player.bounty_micros + 70_000
    assert sum(pickup.bonus_value_micros for pickup in room.pickups.values()) == player.bonus_bounty_micros + 23_001


def test_cashed_out_snake_ranks_below_a_live_snake(cashout_room):
    room, player, opponent, _ = cashout_room
    player.alive = False
    player.cashed_out = True
    assert player.round_score_micros > opponent.round_score_micros
    assert [entry["participant_id"] for entry in room.standings()] == [opponent.id, player.id]


async def test_cashout_settlement_credits_each_source_and_deduplicates(monkeypatch):
    participant = SimpleNamespace(
        id="p1", round_id="round", user_id="u1", state="alive", bounty_micros=250_000,
        bonus_bounty_micros=180_000, bonus_earnings_micros=0,
    )
    wallet = SimpleNamespace(
        balance_micros=1_000_000, bonus_balance_micros=70_000, hosted_deposit_micros=10_000_000,
        permanent_score_micros=85_000, snk_coin_micros=30_000,
    )
    ledger = []

    class Database:
        async def get(self, model, key, *, with_for_update):
            assert model is game.Participant and key == participant.id and with_for_update
            return participant

        async def execute(self, query):
            return SimpleNamespace(one=lambda: (250_000, 0, 180_000, 0))

        async def scalar(self, query):
            return False

        def add(self, entry):
            ledger.append(entry)

    async def lock_wallet(db, user_id):
        assert user_id == participant.user_id
        return wallet

    monkeypatch.setattr(economy, "locked_wallet", lock_wallet)
    db = Database()
    with pytest.raises(RuntimeError, match="Invalid bounty payout"):
        await economy.settle_cashout(db, participant.id, 80_000, 2, 3, 1)
    assert not ledger
    receipt = await economy.settle_cashout(db, participant.id, 80_000, 2, 3, 1, bonus_round_score_micros=30_001)
    duplicate = await economy.settle_cashout(db, participant.id, 5_000_000, 19, 27, 8)

    assert receipt == duplicate == economy.CashoutReceipt(
        80_000, 80_000, 1_049_999, 165_000, bonus_payout_micros=30_001, bonus_balance_micros=100_001,
    )
    assert participant.state == "cashed_out"
    assert (participant.kills, participant.round_score_micros, participant.collected_stars, participant.collected_snk_coins) == (1, 80_000, 2, 3)
    assert wallet.hosted_deposit_micros == 10_000_000
    assert wallet.snk_coin_micros == 120_000
    entry, = ledger
    assert (entry.kind, entry.amount_micros, entry.bonus_amount_micros) == ("round_cashout", 80_000, 30_001)


async def test_arena_power_debits_bonus_before_cash_once_without_inventory(monkeypatch):
    wallet = SimpleNamespace(
        balance_micros=100_000, bonus_balance_micros=10_000, hosted_deposit_micros=4_000_000, speed_boosts=0,
    )
    ledger = {}

    async def lock_wallet(db, user_id):
        assert user_id == "u1"
        return wallet

    class Database:
        async def scalar(self, query):
            return ledger.get(query.whereclause.right.value)

        def add(self, entry):
            ledger[entry.idempotency_key] = entry

    db = Database()
    monkeypatch.setattr(economy, "locked_wallet", lock_wallet)
    request = dict(user_id="u1", round_id="round", participant_id="p1", item_code="speed", request_id=str(uuid4()))
    assert await economy.purchase_arena_power(db, **request) == (True, 60_000, 0)
    assert await economy.purchase_arena_power(db, **request) == (False, 60_000, 0)
    with pytest.raises(HTTPException, match="معرّف الطلب"):
        await economy.purchase_arena_power(db, **{**request, "item_code": "magnet"})
    with pytest.raises(HTTPException, match="الرصيد غير كافٍ"):
        await economy.purchase_arena_power(db, **{**request, "item_code": "camera", "request_id": str(uuid4())})
    with pytest.raises(HTTPException, match="الحلبة"):
        await economy.purchase_store_item(db, SimpleNamespace(id="u1"), "speed", 1)
    assert wallet.hosted_deposit_micros == 4_000_000
    assert wallet.speed_boosts == 0
    entry, = ledger.values()
    assert entry.kind == "arena_power_purchase"
    assert entry.amount_micros == -50_000
    assert entry.bonus_amount_micros == -10_000
    assert entry.round_id == "round"


async def test_speed_tap_and_held_release_have_a_single_bounded_purchase(monkeypatch):
    room = GameRoom("round", 1)
    snake = room._new_snake("p1", "Player", "u1")
    opponent = room._new_snake("p2", "Opponent", "u2")
    room.snakes = {snake.id: snake, opponent.id: opponent}
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(game, "time", SimpleNamespace(monotonic=lambda: clock.now))
    charges = set()

    async def purchase(db, *, request_id, **_):
        fresh = request_id not in charges
        charges.add(request_id)
        return fresh, 50_000 - (len(charges) - 1) * 50_000, 0

    async def transaction(callback):
        return await callback(None)

    monkeypatch.setattr(game, "purchase_arena_power", purchase)
    monkeypatch.setattr(game, "run_transaction", transaction)
    tap = str(uuid4())
    with pytest.raises(HTTPException):
        await room.activate_power(snake.id, "speed", tap, held=False)
    assert not charges

    room.state = "running"
    assert await room.activate_power(snake.id, "speed", tap, held=False) == (True, 50_000, 0)
    assert await room.activate_power(snake.id, "speed", str(uuid4()), held=False) == (False, None, None)
    room.release_power(snake.id, "speed", tap)
    assert room._snake_snapshot(snake, clock.now)["powers"]["speed"]
    clock.now += game.BOOST_SECONDS
    assert not room._snake_snapshot(snake, clock.now)["powers"]["speed"]
    assert await room.activate_power(snake.id, "speed", tap, held=False) == (False, 50_000, 0)
    assert not room._snake_snapshot(snake, clock.now)["powers"]["speed"]

    held = str(uuid4())
    assert await room.activate_power(snake.id, "speed", held, held=True) == (True, 0, 0)
    room.release_power(snake.id, "speed", tap)
    assert room._snake_snapshot(snake, clock.now)["powers"]["speed"]
    room.release_power(snake.id, "speed", held)
    assert not room._snake_snapshot(snake, clock.now)["powers"]["speed"]
    opponent.alive = False
    with pytest.raises(HTTPException):
        await room.activate_power(snake.id, "speed", str(uuid4()), held=False)
    opponent.alive = True
    snake.alive = False
    with pytest.raises(HTTPException):
        await room.activate_power(snake.id, "speed", str(uuid4()), held=True)
    assert charges == {tap, held}


@pytest.fixture
def collection_round(monkeypatch, round_settlements):
    clock = SimpleNamespace(now=100.0)
    original_sleep = asyncio.sleep

    async def advance(seconds):
        clock.now += seconds
        await original_sleep(0)

    monkeypatch.setattr(game, "time", SimpleNamespace(monotonic=lambda: clock.now, time=lambda: clock.now))
    monkeypatch.setattr(game.asyncio, "sleep", advance)
    room = GameRoom("collection-round", 50)
    room.state = "running"
    room.started_at = clock.now
    winner = room._new_snake("winner", "Winner", "u1")
    winner.x, winner.y, winner.angle = 300, 500, 0
    winner.body = [(winner.x, winner.y)]
    winner.round_score_micros = 18_000
    loser = room._new_snake("loser", "Loser", "u2")
    loser.x, loser.y = 2000, 1100
    loser.body = [(loser.x, loser.y)]
    loser.alive = False
    loser.death_reason = "snake"
    room.snakes = {winner.id: winner, loser.id: loser}
    room.websockets = {winner.id: Socket(), loser.id: Socket()}
    return room, winner, loser, clock


async def test_last_survivor_gets_ten_seconds_to_move_collect_and_bank_once(collection_round, round_settlements):
    room, winner, _, clock = collection_round
    started = clock.now
    room.pickups["nearby"] = game.Pickup("nearby", "star", 475, 500, 7_000)
    room.pickups["distant"] = game.Pickup("distant", "star", 2200, 1200, 9_000)
    observed_scores = []
    original_simulate = room._simulate

    async def simulate(dt, **options):
        assert round_settlements.survivors == []
        assert clock.now < room.collection_deadline
        await original_simulate(dt, **options)
        observed_scores.append(winner.round_score_micros)

    room._simulate = simulate
    await asyncio.wait_for(room._game_loop(), 1)
    await room.finish()

    assert clock.now - started == pytest.approx(10, abs=.001)
    assert room.collection_deadline == started + 10
    assert winner.x > 1600 and winner.alive
    assert observed_scores[0] == 18_000 and observed_scores[-1] == 25_000
    assert "nearby" not in room.pickups and "distant" in room.pickups
    assert round_settlements.survivors == [(winner.id, 25_000, True)]
    assert round_settlements.fund == [room.round_id]
    result = await room.websockets[winner.id].wait_for_event("round_complete", end_reason="last_survivor")
    assert result["player"]["earnings_micros"] == 25_000
    countdown = [event["collection_remaining_seconds"] for event in room.websockets[winner.id].messages
                 if event["type"] == "snapshot"]
    assert countdown[0] == 10 and countdown[-1] == 1
    assert countdown == sorted(countdown, reverse=True)


async def test_survivor_collection_extends_past_normal_round_timeout(collection_round, round_settlements):
    room, winner, _, clock = collection_round
    clock.now = room.started_at + room.duration - .5
    started = clock.now
    await asyncio.wait_for(room._game_loop(), 1)

    assert clock.now == pytest.approx(started + 10, abs=.001)
    assert clock.now > room.started_at + room.duration
    assert room.state == "complete"
    assert round_settlements.survivors == [(winner.id, 18_000, True)]
    await room.websockets[winner.id].wait_for_event("round_complete", end_reason="last_survivor", winner_id=winner.id)


async def test_wall_crash_during_collection_ends_without_awarding_lost_score(collection_round, round_settlements):
    room, winner, _, clock = collection_round
    winner.x = game.ARENA_WIDTH - game.WALL_MARGIN - game.BASE_SPEED * .2
    winner.body = [(winner.x, winner.y)]
    started = clock.now
    await asyncio.wait_for(room._game_loop(), 1)

    assert clock.now - started < 1
    assert not winner.alive and winner.death_reason == "wall"
    assert winner.round_score_micros == winner.earnings_micros == 0
    assert round_settlements.survivors == []
    assert round_settlements.drops == [(None, winner.id, winner.bounty_micros + 18_000)]
    assert round_settlements.fund == [room.round_id]
    await room.websockets[winner.id].wait_for_event("round_complete", end_reason="no_survivor", winner_id=None)


async def test_expired_collection_cannot_collect_one_more_pickup(collection_round, round_settlements):
    room, winner, _, clock = collection_round
    room.collection_survivor_id = winner.id
    room.collection_deadline = clock.now
    room.pickups["too-late"] = game.Pickup("too-late", "star", winner.x, winner.y, 100_000)
    before = winner.x
    await asyncio.wait_for(room._game_loop(), 1)

    assert winner.x == before
    assert "too-late" in room.pickups
    assert round_settlements.survivors == [(winner.id, 18_000, True)]


async def test_new_cashout_or_power_purchase_is_blocked_during_survivor_collection(collection_round):
    room, winner, _, clock = collection_round
    assert not room._last_survivor_ends_round(clock.now)
    assert room.snapshot(0)["collection_remaining_seconds"] == 10
    assert room.snapshot(0)["collection_survivor_id"] == winner.id
    assert not room.snapshot(0)["cashout_available"]
    room.input(winner.id, math.pi / 2, 1)
    assert winner.angle == math.pi / 2
    with pytest.raises(HTTPException):
        await room.request_cashout(winner.id, str(uuid4()))
    with pytest.raises(HTTPException):
        await room.activate_power(winner.id, "magnet", str(uuid4()), held=False)
    clock.now += 3
    assert not room._last_survivor_ends_round(clock.now)
    assert room.collection_deadline == 110
    assert room.snapshot(3)["collection_remaining_seconds"] == 7
