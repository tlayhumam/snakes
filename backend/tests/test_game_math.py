import math

from app.game import ARENA_HEIGHT, ARENA_WIDTH, BOT_PALETTE, GameRoom, Pickup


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
    for snake in room.snakes.values():
        column, row = int(snake.x // 200), int(snake.y // 180)
        assert (column, row) not in occupied
        occupied.add((column, row))
        center = ((column + .5) * 200, (row + .5) * 180)
        assert len(set(snake.body)) == 28
        assert snake.body[-1] == (snake.x, snake.y)
        assert all(math.dist(center, point) < 56 for point in snake.body)
        assert all((int(x // 200), int(y // 180)) == (column, row) for x, y in snake.body)
        length = sum(math.dist(x, y) for x, y in zip(snake.body, snake.body[1:]))
        assert 130 < length < 150
        dx = snake.x - snake.body[-2][0]
        dy = snake.y - snake.body[-2][1]
        assert (dx * math.cos(snake.angle) + dy * math.sin(snake.angle)) / math.hypot(dx, dy) > .99
        if column in (0, 6):
            assert (1 if column == 0 else -1) * math.cos(snake.angle) > 0
        if row in (0, 4):
            assert (1 if row == 0 else -1) * math.sin(snake.angle) > 0

    assert room.snakes["0"].color == "#ffc238"
    assert {(snake.color, snake.accent) for snake in room.snakes.values() if snake.is_bot} == set(BOT_PALETTE)
    for _ in range(3):
        await room._simulate(1 / 20)
    assert all(snake.alive for snake in room.snakes.values())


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
