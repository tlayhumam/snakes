import asyncio
import json
import math
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app import economy, game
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
    design = {"kind": "flag", "country": "TR"}

    async def start_reservation(callback):
        profile = SimpleNamespace(primary_color="#c01065", secondary_color="#c0f0a0", pattern="stars", design=design)
        return [
            (SimpleNamespace(id="p1", user_id="u1", display_name="لاعب", bounty_micros=250_000), profile, 1_000_000),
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
    assert (start["arena_width"], start["arena_height"]) == (2380, 1360)
    assert start["duration"] == 60
    assert start["body_collision_grace_seconds"] == 5
    assert start["cashout_duration_seconds"] == 5
    assert start["power_prices_micros"] == {"magnet": 250_000, "speed": 50_000, "camera": 500_000}
    assert start["balance_micros"] == 1_000_000
    assert start["snake_designs"] == {"p1": design}
    initial_snapshot = await socket.wait_for_event("snapshot")
    assert "snake_designs" not in initial_snapshot
    assert all("design" not in snake for snake in initial_snapshot["snakes"])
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
    assert result["end_reason"] == "time_limit"
    assert result["winner_id"] is None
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
            (SimpleNamespace(id=f"p{number}", user_id=f"u{number}", display_name=f"Player {number}", bounty_micros=5_000), None, number * 100_000)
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
    assert not any(snake.is_bot for snake in room.snakes.values())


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


@pytest.fixture
def round_settlements(monkeypatch):
    round_row = SimpleNamespace(state="running")
    participants = {}
    drops, banked, refunds = [], [], []

    class Database:
        async def get(self, model, key, *, with_for_update=False):
            if model is game.Round:
                assert with_for_update
                return round_row
            assert model is game.Participant
            return participants.setdefault(key, SimpleNamespace(kills=0))

    async def transaction(callback):
        return await callback(Database())

    async def record_star_drop(db, round_id, killer_id, victim_id, dropped_micros):
        drops.append((killer_id, victim_id, dropped_micros))

    async def bank_round_progress(db, participant_id, score_micros, stars, coins):
        banked.append((participant_id, score_micros))

    async def refund_survivor(db, participant_id):
        refunds.append(participant_id)

    monkeypatch.setattr(game, "run_transaction", transaction)
    monkeypatch.setattr(game, "record_star_drop", record_star_drop)
    monkeypatch.setattr(game, "bank_round_progress", bank_round_progress)
    monkeypatch.setattr(game, "refund_survivor", refund_survivor)
    monkeypatch.setattr(game.GameRoom, "_sync_hourly_coins", lambda room: None)
    monkeypatch.setattr(game.random, "random", lambda: 1.0)
    return SimpleNamespace(row=round_row, participants=participants, drops=drops, banked=banked, refunds=refunds)


@pytest.mark.parametrize("bot_wins", (False, True))
async def test_last_survivor_ends_round_and_settles_immediately(round_settlements, bot_wins):
    room = GameRoom("round", 50)
    winner = room._new_snake("winner", "Winner", None if bot_wins else "u1", bot_wins)
    loser = room._new_snake("loser", "Loser", "u2", False)
    winner.x, winner.y, winner.angle = 250, 250, 0
    winner.round_score_micros = 18_000
    loser.x, loser.y, loser.angle = 1, 150, math.pi
    loser.round_score_micros = 12_000
    room.state = "running"
    room.started_at = game.time.monotonic()
    room.snakes = {snake.id: snake for snake in (winner, loser)}
    room.websockets = {"loser": Socket()}
    if not bot_wins:
        room.websockets["winner"] = Socket()

    await asyncio.wait_for(room._game_loop(), 1)

    assert room.state == round_settlements.row.state == "complete"
    loser_socket = room.websockets["loser"]
    assert [message["type"] for message in loser_socket.messages] == ["elimination", "round_complete", "round.end"]
    result = await loser_socket.wait_for_event("round_complete", end_reason="last_survivor", winner_id=winner.id)
    await loser_socket.wait_for_event("round.end", end_reason="last_survivor", winner_id=winner.id)
    assert result["top_three"][0]["participant_id"] == winner.id
    assert result["top_three"][0]["is_bot"] == bot_wins
    assert result["player"]["survived"] is False
    assert result["player"]["refunded_bounty_micros"] == 0
    assert round_settlements.drops == [(None, loser.id, loser.bounty_micros + 12_000)]
    expected_banked = [(loser.id, 0)]
    if not bot_wins:
        expected_banked.insert(0, (winner.id, 18_000))
        winner_result = await room.websockets["winner"].wait_for_event("round_complete")
        assert winner_result["player"]["refunded_bounty_micros"] == winner.bounty_micros
    assert round_settlements.banked == expected_banked
    assert round_settlements.refunds == ([] if bot_wins else [winner.id])


async def test_simultaneous_collisions_eliminate_both_before_settling(monkeypatch, round_settlements):
    monkeypatch.setattr(game, "BODY_COLLISION_GRACE_SECONDS", 0)
    room = GameRoom("round", 1)
    first = room._new_snake("p1", "First", "u1", False)
    second = room._new_snake("p2", "Second", "u2", False)
    first.x, first.y, first.angle = 150, 150, 0
    second.x, second.y, second.angle = 200, 200, 0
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
    assert round_settlements.drops == [
        (second.id, first.id, first.bounty_micros),
        (first.id, second.id, second.bounty_micros),
    ]
    assert round_settlements.banked == [(first.id, 0), (second.id, 0)]
    assert round_settlements.refunds == []
    assert [row.kills for row in round_settlements.participants.values()] == [1, 1]


async def test_last_survivor_cannot_buy_power_during_final_tick(monkeypatch, round_settlements):
    room = GameRoom("round", 1)
    winner = room._new_snake("winner", "Winner", "u1", False)
    winner.x, winner.y, winner.angle = 250, 250, 0
    room.snakes[winner.id] = winner
    for pid in ("bot1", "bot2"):
        bot = room._new_snake(pid, pid, None, True)
        bot.x, bot.y, bot.angle = 1, 150, math.pi
        room.snakes[pid] = bot
    purchase_blocked = []

    async def broadcast(event):
        if event["type"] == "elimination" and event["victim_id"] == "bot1":
            assert room.snakes["bot2"].alive
            with pytest.raises(HTTPException) as rejection:
                await room.activate_power(winner.id, "speed", str(uuid4()), held=False)
            assert rejection.value.status_code == 409
            purchase_blocked.append(True)

    monkeypatch.setattr(room, "broadcast", broadcast)
    room.state = "running"
    room.started_at = game.time.monotonic()

    await asyncio.wait_for(room._game_loop(), 1)

    assert purchase_blocked == [True]
    assert room.state == "complete"
    assert round_settlements.refunds == [winner.id]


@pytest.fixture
def cashout_room(monkeypatch, round_settlements):
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(game, "time", SimpleNamespace(monotonic=lambda: clock.now, time=lambda: clock.now))
    room = GameRoom("cashout-round", 50)
    room.state = "running"
    room.started_at = clock.now
    player = room._new_snake("p1", "Player", "u1", False)
    opponent = room._new_snake("p2", "Opponent", "u2", False)
    player.x, player.y, player.angle = 240, 240, 0
    player.body = [(player.x, player.y)]
    opponent.x, opponent.y, opponent.angle = 400, 400, 0
    opponent.body = [(opponent.x, opponent.y)]
    room.snakes = {snake.id: snake for snake in (player, opponent)}
    room.websockets = {snake.id: Socket() for snake in (player, opponent)}
    player.round_score_micros = 70_000
    player.collected_stars = 3
    player.collected_snk_coins = 2
    return room, player, opponent, clock


async def test_cashout_locks_controls_and_pays_once_after_five_seconds(monkeypatch, round_settlements, cashout_room):
    room, player, opponent, clock = cashout_room
    payouts = []

    async def settle_cashout(db, participant_id, score, stars, coins, kills):
        payouts.append((participant_id, score, stars, coins, kills))
        return economy.CashoutReceipt(score + player.bounty_micros, score, 1_000_000, 20_000)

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
    player.speed_active_until = player.magnet_active_until = 107.0
    player.held_speed_request_id = str(uuid4())
    player.camera_active = True
    started = await room.request_cashout(player.id, request_id)
    assert started["type"] == "cashout.started"
    assert started["remaining_seconds"] == 5
    player_snapshot = room.snapshot(5)["snakes"][0]
    assert player_snapshot["cashout_value_micros"] == player.round_score_micros + player.bounty_micros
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
    assert receipt["payout_micros"] == 70_000 + player.bounty_micros
    assert await room.request_cashout(player.id, request_id) == receipt
    assert not player.alive
    assert payouts == [(player.id, 70_000, 3, 2, 0)]
    assert round_settlements.drops == [(None, opponent.id, opponent.bounty_micros)]
    assert round_settlements.banked == [(opponent.id, 0)]
    assert round_settlements.refunds == []
    assert all(event["type"] != "round_complete" for event in room.websockets[player.id].messages)


@pytest.mark.parametrize("reason", ("wall", "snake"))
async def test_cashout_crash_on_payout_tick_drops_stars_and_loses_coins(monkeypatch, round_settlements, cashout_room, reason):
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
    assert await room.request_cashout(player.id, request_id) == failed
    assert player.collected_snk_coins == 0
    assert round_settlements.drops == [(opponent.id if reason == "snake" else None, player.id, player.bounty_micros + 70_000)]
    assert round_settlements.banked == [(player.id, 0), (opponent.id, 0)]
    assert round_settlements.refunds == [opponent.id]
    assert sum(pickup.value_micros for pickup in room.pickups.values()) == player.bounty_micros + 70_000


def test_cashed_out_snake_ranks_below_a_live_snake(cashout_room):
    room, player, opponent, _ = cashout_room
    player.alive = False
    player.cashed_out = True
    assert player.round_score_micros > opponent.round_score_micros
    assert [entry["participant_id"] for entry in room.standings()] == [opponent.id, player.id]


async def test_cashout_settlement_credits_only_demo_balance_and_deduplicates(monkeypatch):
    participant = SimpleNamespace(id="p1", round_id="round", user_id="u1", state="alive", bounty_micros=250_000)
    wallet = SimpleNamespace(
        balance_micros=1_000_000, hosted_deposit_micros=10_000_000, permanent_score_micros=85_000, snk_coin_micros=30_000,
    )
    ledger = []

    class Database:
        async def get(self, model, key, *, with_for_update):
            assert model is game.Participant and key == participant.id and with_for_update
            return participant

        def add(self, entry):
            ledger.append(entry)

    async def lock_wallet(db, user_id):
        assert user_id == participant.user_id
        return wallet

    monkeypatch.setattr(economy, "locked_wallet", lock_wallet)
    db = Database()
    receipt = await economy.settle_cashout(db, participant.id, 80_000, 2, 3, 1)
    duplicate = await economy.settle_cashout(db, participant.id, 5_000_000, 19, 27, 8)

    assert receipt == duplicate == economy.CashoutReceipt(330_000, 80_000, 1_330_000, 85_000)
    assert participant.state == "cashed_out"
    assert (participant.kills, participant.round_score_micros, participant.collected_stars, participant.collected_snk_coins) == (1, 80_000, 2, 3)
    assert wallet.hosted_deposit_micros == 10_000_000
    assert wallet.snk_coin_micros == 120_000
    assert [(entry.kind, entry.amount_micros) for entry in ledger] == [
        ("survivor_refund", 250_000), ("round_cashout", 80_000),
    ]


async def test_arena_power_debits_demo_balance_once_without_inventory(monkeypatch):
    wallet = SimpleNamespace(balance_micros=100_000, hosted_deposit_micros=4_000_000, speed_boosts=0)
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
    assert await economy.purchase_arena_power(db, **request) == (True, 50_000)
    assert await economy.purchase_arena_power(db, **request) == (False, 50_000)
    with pytest.raises(HTTPException, match="معرّف الطلب"):
        await economy.purchase_arena_power(db, **{**request, "item_code": "magnet"})
    with pytest.raises(HTTPException, match="الرصيد التجريبي"):
        await economy.purchase_arena_power(db, **{**request, "item_code": "camera", "request_id": str(uuid4())})
    with pytest.raises(HTTPException, match="الحلبة"):
        await economy.purchase_store_item(db, SimpleNamespace(id="u1"), "speed", 1)
    assert wallet.hosted_deposit_micros == 4_000_000
    assert wallet.speed_boosts == 0
    entry, = ledger.values()
    assert entry.kind == "arena_power_purchase"
    assert entry.amount_micros == -50_000
    assert entry.round_id == "round"


async def test_speed_tap_and_held_release_have_a_single_bounded_purchase(monkeypatch):
    room = GameRoom("round", 1)
    snake = room._new_snake("p1", "Player", "u1", False)
    bot = room._new_snake("bot", "Bot", None, True)
    room.snakes = {snake.id: snake, bot.id: bot}
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(game, "time", SimpleNamespace(monotonic=lambda: clock.now))
    charges = set()

    async def purchase(db, *, request_id, **_):
        fresh = request_id not in charges
        charges.add(request_id)
        return fresh, 100_000 - len(charges) * 50_000

    async def transaction(callback):
        return await callback(None)

    monkeypatch.setattr(game, "purchase_arena_power", purchase)
    monkeypatch.setattr(game, "run_transaction", transaction)
    tap = str(uuid4())
    with pytest.raises(HTTPException):
        await room.activate_power(snake.id, "speed", tap, held=False)
    assert not charges

    room.state = "running"
    assert await room.activate_power(snake.id, "speed", tap, held=False) == (True, 50_000)
    assert await room.activate_power(snake.id, "speed", str(uuid4()), held=False) == (False, None)
    room.release_power(snake.id, "speed", tap)
    assert room._snake_snapshot(snake, clock.now)["powers"]["speed"]
    clock.now += game.BOOST_SECONDS
    assert not room._snake_snapshot(snake, clock.now)["powers"]["speed"]
    assert await room.activate_power(snake.id, "speed", tap, held=False) == (False, 50_000)
    assert not room._snake_snapshot(snake, clock.now)["powers"]["speed"]

    held = str(uuid4())
    assert await room.activate_power(snake.id, "speed", held, held=True) == (True, 0)
    room.release_power(snake.id, "speed", tap)
    assert room._snake_snapshot(snake, clock.now)["powers"]["speed"]
    room.release_power(snake.id, "speed", held)
    assert not room._snake_snapshot(snake, clock.now)["powers"]["speed"]
    bot.alive = False
    with pytest.raises(HTTPException):
        await room.activate_power(snake.id, "speed", str(uuid4()), held=False)
    bot.alive = True
    snake.alive = False
    with pytest.raises(HTTPException):
        await room.activate_power(snake.id, "speed", str(uuid4()), held=True)
    assert charges == {tap, held}
