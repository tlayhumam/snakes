import math

import pytest

from app.game import (
    ARENA_HEIGHT, ARENA_WIDTH, BASE_SPEED, BODY_COLLISION_GRACE_SECONDS, BOOST_SPEED, BOT_PALETTE,
    SPAWN_COLUMNS, SPAWN_ROWS, WALL_MARGIN, GameRoom, Pickup,
)


def test_new_snakes_spawn_inside_the_arena():
    room = GameRoom("round", 1)
    snake = room._new_snake("p1", "لاعب", "u1", False)
    assert 0 < snake.x < ARENA_WIDTH
    assert 0 < snake.y < ARENA_HEIGHT
    assert len(snake.body) == 28


async def test_full_room_spawns_visible_nonoverlapping_trails():
    room = GameRoom("full-round", 1)
    room.state = "running"
    room.snakes = {
        str(number): room._new_snake(str(number), f"Player {number}", "u0" if number == 0 else None, number != 0)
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
    assert {(snake.color, snake.accent) for snake in room.snakes.values() if snake.is_bot} == set(BOT_PALETTE)
    for _ in range(3):
        await room._simulate(1 / 20)
    assert all(snake.alive for snake in room.snakes.values())


async def test_opening_grace_protects_body_contact_but_walls_are_lethal(monkeypatch):
    room = GameRoom("opening", 1)
    room.state = "running"
    runner = room._new_snake("runner", "Runner", None, True)
    rival = room._new_snake("rival", "Rival", None, True)
    wall = room._new_snake("wall", "Wall", "u1", False)
    runner.x, runner.y, runner.angle = 1000, 500, 0
    runner.body = [(runner.x, runner.y)]
    rival.x, rival.y, rival.angle = 1030, 610, 0
    rival.body = [(1010, 500)] + [(1030, 610)] * 8
    wall.x, wall.y, wall.angle = ARENA_WIDTH - WALL_MARGIN - 1, 140, 0
    wall.body = [(wall.x, wall.y)]
    room.snakes = {snake.id: snake for snake in (runner, rival, wall)}
    monkeypatch.setattr("app.game.random.uniform", lambda low, high: (low + high) / 2)

    async def skip_wall_death_persistence(_callback):
        pass

    monkeypatch.setattr("app.game.run_transaction", skip_wall_death_persistence)

    await room._simulate(1 / 20, allow_body_collisions=False)
    assert runner.alive
    assert wall.death_reason == "wall"

    await room._simulate(1 / 20)
    assert runner.death_reason == "snake"
    assert rival.kills == 1


@pytest.mark.parametrize(
    ("x", "y", "angle"),
    [
        (90, ARENA_HEIGHT / 2, math.pi),
        (ARENA_WIDTH - 90, ARENA_HEIGHT / 2, 0),
        (ARENA_WIDTH / 2, 90, -math.pi / 2),
        (ARENA_WIDTH / 2, ARENA_HEIGHT - 90, math.pi / 2),
        (ARENA_WIDTH - 90, ARENA_HEIGHT - 90, math.pi / 4),
        (ARENA_WIDTH - 113.6, 89.4, math.radians(269)),
    ],
)
async def test_bot_steers_away_from_walls_at_playing_speed(monkeypatch, x, y, angle):
    room = GameRoom("border-turn", 1)
    room.state = "running"
    bot = room._new_snake("bot", "Bot", None, True)
    bot.x, bot.y, bot.angle = x, y, angle
    bot.body = [(x, y)]
    room.snakes[bot.id] = bot
    monkeypatch.setattr("app.game.random.uniform", lambda low, high: (low + high) / 2)
    step = 1 / 20

    for _ in range(50):
        previous = (bot.x, bot.y)
        await room._simulate(step, allow_body_collisions=False)
        assert bot.alive
        assert WALL_MARGIN <= bot.x <= ARENA_WIDTH - WALL_MARGIN
        assert WALL_MARGIN <= bot.y <= ARENA_HEIGHT - WALL_MARGIN
        assert math.isclose(math.dist((bot.x, bot.y), previous), BASE_SPEED * step)

    assert math.cos(bot.angle - angle) < .9


async def test_round_uses_normal_and_boosted_movement_speeds():
    room = GameRoom("tempo", 1)
    runner = room._new_snake("runner", "Runner", "u1", False)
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
    snake = room._new_snake("p1", "لاعب", "u1", False)
    room.pickups["star"] = Pickup("star", "star", snake.x, snake.y, 12_500)
    room.pickups["coin"] = Pickup("coin", "snk_coin", snake.x, snake.y, 30_000)

    room._collect_pickups(snake)

    assert snake.round_score_micros == 12_500
    assert snake.collected_stars == 1
    assert snake.collected_snk_coins == 1
    assert room.pickups == {}
