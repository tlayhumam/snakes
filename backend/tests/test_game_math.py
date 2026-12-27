import math

import pytest

from app.game import (
    ARENA_HEIGHT, ARENA_WIDTH, BASE_SPEED, BODY_COLLISION_GRACE_SECONDS, BOOST_SPEED,
    SPAWN_COLUMNS, SPAWN_ROWS, WALL_MARGIN, GameRoom, Pickup,
)


def test_new_snakes_spawn_inside_the_arena():
    room = GameRoom("round", 1)
    snake = room._new_snake("p1", "لاعب", "u1")
    assert 0 < snake.x < ARENA_WIDTH
    assert 0 < snake.y < ARENA_HEIGHT
    assert len(snake.body) == 28


async def test_full_room_spawns_visible_nonoverlapping_trails_without_synthetic_score(monkeypatch):
    room = GameRoom("full-round", 1)
    room.state = "running"
    room.snakes = {
        str(number): room._new_snake(str(number), f"Player {number}", f"u{number}")
        for number in range(30)
    }

    occupied = set()
    cell_width = ARENA_WIDTH / SPAWN_COLUMNS
    cell_height = ARENA_HEIGHT / SPAWN_ROWS
    opening_travel = BASE_SPEED * BODY_COLLISION_GRACE_SECONDS
    for snake in room.snakes.values():
        column, row = int(snake.x // cell_width), int(snake.y // cell_height)
        assert (column, row) not in occupied
        occupied.add((column, row))
        center = ((column + .5) * cell_width, (row + .5) * cell_height)
        assert len(set(snake.body)) == 28
        assert snake.body[-1] == (snake.x, snake.y)
        assert all(math.dist(center, point) < 56 for point in snake.body)
        assert all((int(x // cell_width), int(y // cell_height)) == (column, row) for x, y in snake.body)
        length = sum(math.dist(x, y) for x, y in zip(snake.body, snake.body[1:]))
        assert 130 < length < 150
        dx = snake.x - snake.body[-2][0]
        dy = snake.y - snake.body[-2][1]
        assert (dx * math.cos(snake.angle) + dy * math.sin(snake.angle)) / math.hypot(dx, dy) > .99
        if column in (0, SPAWN_COLUMNS - 1):
            assert (1 if column == 0 else -1) * math.cos(snake.angle) > 0
        if row in (0, SPAWN_ROWS - 1):
            assert (1 if row == 0 else -1) * math.sin(snake.angle) > 0
        assert WALL_MARGIN < snake.x + opening_travel * math.cos(snake.angle) < ARENA_WIDTH - WALL_MARGIN
        assert WALL_MARGIN < snake.y + opening_travel * math.sin(snake.angle) < ARENA_HEIGHT - WALL_MARGIN

    assert room.snakes["0"].color == "#ffc238"
    monkeypatch.setattr("app.game.random.random", lambda: 0.0)
    for _ in range(3):
        await room._simulate(1 / 20)
    assert all(snake.alive for snake in room.snakes.values())
    assert all(snake.round_score_micros == 0 for snake in room.snakes.values())


async def test_opening_grace_protects_body_contact_but_walls_are_lethal(monkeypatch):
    room = GameRoom("opening", 1)
    room.state = "running"
    runner = room._new_snake("runner", "Runner", "u1")
    rival = room._new_snake("rival", "Rival", "u2")
    wall = room._new_snake("wall", "Wall", "u3")
    runner.x, runner.y, runner.angle = 1000, 500, 0
    runner.body = [(runner.x, runner.y)]
    rival.x, rival.y, rival.angle = 1030, 610, 0
    rival.body = [(1010, 500)] + [(1030, 610)] * 8
    wall.x, wall.y, wall.angle = ARENA_WIDTH - WALL_MARGIN - 1, 140, 0
    wall.body = [(wall.x, wall.y)]
    room.snakes = {snake.id: snake for snake in (runner, rival, wall)}
    monkeypatch.setattr("app.game.random.uniform", lambda low, high: (low + high) / 2)

    async def skip_elimination_persistence(_callback):
        pass

    monkeypatch.setattr("app.game.run_transaction", skip_elimination_persistence)

    await room._simulate(1 / 20, allow_body_collisions=False)
    assert runner.alive
    assert wall.death_reason == "wall"

    await room._simulate(1 / 20)
    assert runner.death_reason == "snake"
    assert rival.kills == 1


async def test_round_uses_normal_and_boosted_movement_speeds():
    room = GameRoom("tempo", 1)
    runner = room._new_snake("runner", "Runner", "u1")
    runner.x, runner.y, runner.angle = 100, 100, 0
    room.snakes[runner.id] = runner
    step = 1 / 20

    await room._simulate(step)
    assert math.isclose(runner.x, 100 + BASE_SPEED * step)
    runner.speed_active_until = math.inf
    await room._simulate(step)
    assert math.isclose(runner.x, 100 + (BASE_SPEED + BOOST_SPEED) * step)


def test_collecting_stars_builds_at_risk_score_and_coin_inventory():
    room = GameRoom("round", 10)
    snake = room._new_snake("p1", "لاعب", "u1")
    room.pickups["star"] = Pickup("star", "star", snake.x, snake.y, 12_500)
    room.pickups["coin"] = Pickup("coin", "snk_coin", snake.x, snake.y, 30_000)

    room._collect_pickups(snake)

    assert snake.round_score_micros == 12_500
    assert snake.collected_stars == 1
    assert snake.collected_snk_coins == 1
    assert room.pickups == {}


def test_snapshot_acknowledges_only_accepted_monotonic_steering_without_changing_position():
    room = GameRoom("prediction", 1)
    room.state = "running"
    snake = room._new_snake("human", "Player", "user")
    room.snakes[snake.id] = snake
    origin, trail = (snake.x, snake.y), list(snake.body)
    assert room._snake_snapshot(snake, 10)["last_input_sequence"] == 0
    room.input(snake.id, math.pi / 2, 4)
    assert room._snake_snapshot(snake, 10)["last_input_sequence"] == 4
    assert snake.angle == math.pi / 2
    for angle, sequence in ((0, 4), (0, 3), (0, 0), (0, -1), (math.nan, 5), (math.inf, 6), (-math.inf, 7)):
        room.input(snake.id, angle, sequence)
        assert room._snake_snapshot(snake, 10)["last_input_sequence"] == 4
        assert snake.angle == math.pi / 2
    room.input(snake.id, math.pi, 8)
    assert room._snake_snapshot(snake, 10)["last_input_sequence"] == 8
    assert (snake.x, snake.y) == origin and snake.body == trail


@pytest.mark.parametrize("blocked", ("bot", "dead", "cashout", "not_running"))
def test_ineligible_steering_does_not_advance_the_snapshot_acknowledgement(blocked):
    room = GameRoom("prediction", 1)
    room.state = "running"
    snake = room._new_snake("human", "Player", "user")
    room.snakes[snake.id] = snake
    room.input(snake.id, .5, 2)
    if blocked == "bot": snake.is_bot = True
    if blocked == "dead": snake.alive = False
    if blocked == "cashout": snake.cashout_deadline = 20
    if blocked == "not_running": room.state = "complete"
    room.input(snake.id, 1.5, 99)
    assert snake.last_sequence == 2 and snake.angle == .5
    assert room._snake_snapshot(snake, 10)["last_input_sequence"] == (0 if blocked == "bot" else 2)


def test_snapshot_speed_tracks_the_authoritative_boost_deadline():
    room = GameRoom("prediction", 1)
    snake = room._new_snake("human", "Player", "user")
    assert room._snake_snapshot(snake, 10)["speed"] == BASE_SPEED
    snake.speed_active_until = 15
    assert room._snake_snapshot(snake, 14.999)["speed"] == BOOST_SPEED
    assert room._snake_snapshot(snake, 15)["speed"] == BASE_SPEED
    assert room._snake_snapshot(snake, 15.001)["speed"] == BASE_SPEED
