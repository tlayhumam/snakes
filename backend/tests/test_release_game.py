import asyncio
import json
from types import SimpleNamespace

import pytest

from app.config import Settings
from app.game import GameRoom, QueuedPlayer


class Socket:
    def __init__(self):
        self.messages = []
        self.changed = asyncio.Event()

    async def send_json(self, message):
        self.messages.append(message)
        self.changed.set()

    async def send_text(self, message):
        await self.send_json(json.loads(message))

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


async def test_waiting_room_shares_human_count_and_cancels_without_reserving(monkeypatch):
    async def unexpected_reservation(*args):
        raise AssertionError("Waiting or cancelling must not charge an entry")

    monkeypatch.setattr("app.game.run_transaction", unexpected_reservation)
    room_settings(monkeypatch, 3)
    room = GameRoom("round", 50)
    first, second = Socket(), Socket()
    assert await room.enqueue(first, QueuedPlayer("p1", "u1"))
    assert await room.enqueue(second, QueuedPlayer("p2", "u2"))
    await first.wait_for_event("queue.status", players=2, participant_id="p1")
    await second.wait_for_event("queue.status", players=2, participant_id="p2")
    assert await room.cancel("p2")
    await second.wait_for_event("queue.cancelled")
    await first.wait_for_event("queue.status", players=1)
    assert await room.cancel("p1")
    await asyncio.wait_for(room.queue_task, 1)
    assert room.state == "cancelled"
    assert not room.snakes


@pytest.mark.parametrize("capacity", (2, 30))
async def test_round_uses_stable_player_id_and_authoritative_results(monkeypatch, capacity):
    async def start_reservation(callback):
        profile = SimpleNamespace(primary_color="#c01065", secondary_color="#c0f0a0", pattern="stars")
        return [
            (SimpleNamespace(id="p1", user_id="u1", display_name="لاعب", bounty_micros=250_000), profile),
        ], {}, 60

    async def hold_simulation(room):
        return

    monkeypatch.setattr("app.game.run_transaction", start_reservation)
    monkeypatch.setattr(GameRoom, "_game_loop", hold_simulation)
    room_settings(monkeypatch, capacity)
    room = GameRoom("round", 50)
    socket = Socket()
    assert await room.enqueue(socket, QueuedPlayer("p1", "u1"))
    room.queue_deadline = 0
    room.queue_changed.set()
    start = await socket.wait_for_event("match.start", human_players=1, participant_id="p1")
    assert start["players"] == capacity
    assert start["duration"] == 60
    assert start["body_collision_grace_seconds"] == 2
    await asyncio.wait_for(room.queue_task, 1)
    assert room.snakes["p1"].bounty_micros == 250_000
    assert (room.snakes["p1"].color, room.snakes["p1"].accent, room.snakes["p1"].pattern) == ("#c01065", "#c0f0a0", "stars")
    assert sum(snake.is_bot for snake in room.snakes.values()) == capacity - 1
    room.snakes["p1"].round_score_micros = 200_000
    room.snakes["p1"].kills = 2
    settled = []

    async def capture_settlement(callback):
        settled.append(callback)

    monkeypatch.setattr("app.game.run_transaction", capture_settlement)
    await room.finish()
    await room.finish()
    result = await socket.wait_for_event("round_complete")
    assert len(settled) == 1
    assert len(result["top_three"]) == min(capacity, 3)
    assert result["player"] == result["top_three"][0]
    assert result["player"]["participant_id"] == "p1"
    assert result["player"]["rank"] == 1
    assert result["player"]["earnings_micros"] == 0
    assert result["player"]["refunded_bounty_micros"] == 250_000
    assert result["player"]["segments"] == 28


async def test_two_human_players_start_without_waiting_or_adding_bots(monkeypatch):
    async def start_reservation(callback):
        return [
            (SimpleNamespace(id=f"p{number}", user_id=f"u{number}", display_name=f"Player {number}", bounty_micros=5_000), None)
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
    await first.wait_for_event("match.start", human_players=2, players=2, participant_id="p1")
    await second.wait_for_event("match.start", human_players=2, players=2, participant_id="p2")
    await asyncio.wait_for(room.queue_task, 1)
    assert set(room.snakes) == {"p1", "p2"}
    assert not any(snake.is_bot for snake in room.snakes.values())
