"""Exercise authoritative collision detection against the visible snake geometry."""

import math

import pytest

from app.game import GameRoom, SnakeState


def snake(identity, x, y, angle=0, *, body=None, stars=0, boosted=False):
    if body is None:
        body = [
            (x - math.cos(angle) * step * 7, y - math.sin(angle) * step * 7)
            for step in range(27, -1, -1)
        ]
    return SnakeState(
        id=identity, name=identity, user_id="user-" + identity,
        x=x, y=y, angle=angle, color="#ffc238", body=body,
        collected_stars=stars, speed_active_until=math.inf if boosted else 0,
    )


@pytest.fixture
def collision_room(monkeypatch):
    room = GameRoom("collision-regression", 1)
    room.state = "running"
    eliminated = []
    monkeypatch.setattr(room, "_sync_hourly_coins", lambda: None)

    async def eliminate(victim, killer, *, reason):
        eliminated.append((victim.id, killer.id if killer else None, reason, frozenset(room._pending_deaths)))
        victim.alive = False
        victim.death_reason = reason
        if killer is not None:
            killer.kills += 1

    monkeypatch.setattr(room, "_eliminate", eliminate)
    return room, eliminated


async def test_opponent_neck_is_lethal_instead_of_excluding_the_last_eight_points(collision_room):
    room, eliminated = collision_room
    runner = snake("runner", 180, 300)
    rival = snake("rival", 210, 330, body=[
        (210, 230), (210, 245), (210, 260), (210, 275),
        (210, 290), (210, 300), (210, 315), (210, 330),
    ])
    room.snakes = {runner.id: runner, rival.id: rival}

    await room._simulate(1 / 20)

    assert not runner.alive and rival.alive
    assert rival.kills == 1
    assert [(victim, killer, reason) for victim, killer, reason, _ in eliminated] == [
        (runner.id, rival.id, "snake"),
    ]


@pytest.mark.parametrize("reverse", [False, True])
async def test_head_on_contact_eliminates_both_in_the_same_tick_regardless_of_insertion_order(collision_room, reverse):
    room, eliminated = collision_room
    first = snake("first", 300, 300)
    second = snake("second", 340, 300, math.pi)
    order = [second, first] if reverse else [first, second]
    room.snakes = {player.id: player for player in order}

    await room._simulate(1 / 20)

    assert not first.alive and not second.alive
    assert first.kills == second.kills == 1
    assert {(victim, killer, reason) for victim, killer, reason, _ in eliminated} == {
        (first.id, second.id, "snake"), (second.id, first.id, "snake"),
    }
    assert all(pending == {first.id, second.id} for _, _, _, pending in eliminated)
    assert room._pending_deaths == set()


@pytest.mark.parametrize(("runner_stars", "rival_stars", "distance", "dies"), [
    (0, 0, 23, True),
    (0, 0, 28, False),
    (0, 20, 28, True),
    (20, 0, 29, True),
    (20, 20, 32, True),
    (20, 20, 35, False),
])
async def test_visible_width_and_star_growth_define_contact_without_killing_near_misses(
    collision_room, runner_stars, rival_stars, distance, dies,
):
    room, eliminated = collision_room
    runner = snake("runner", 180, 300, stars=runner_stars)
    rival = snake("rival", 400, 300 + distance, stars=rival_stars,
                  body=[(x, 300 + distance) for x in range(130, 401, 10)])
    room.snakes = {runner.id: runner, rival.id: rival}

    await room._simulate(1 / 20)

    assert runner.alive is not dies
    assert rival.alive
    assert len(eliminated) == int(dies)


async def test_boosted_head_sweep_catches_contact_between_tick_endpoints(collision_room):
    room, eliminated = collision_room
    runner = snake("runner", 300, 300, boosted=True)
    rival = snake("rival", 500, 500, body=[
        (305.375, 500), (305.375, 324.7), (500, 500),
    ])
    # Both endpoints of the boosted movement are outside the contact radius.
    # The middle of its path grazes the opponent's full-width body bend.
    contact_radius = 19 * (.72 + .60)
    assert math.hypot(5.375, 24.7) > contact_radius > 24.7
    room.snakes = {runner.id: runner, rival.id: rival}

    await room._simulate(1 / 20)

    assert not runner.alive and rival.alive
    assert eliminated[0][:3] == (runner.id, rival.id, "snake")


async def test_connected_body_between_sparse_points_is_lethal(collision_room):
    room, eliminated = collision_room
    runner = snake("runner", 300, 250, math.pi / 2)
    rival = snake("rival", 500, 280, body=[(100, 280), (500, 280)])
    room.snakes = {runner.id: runner, rival.id: rival}

    await room._simulate(1 / 20)

    assert not runner.alive and rival.alive
    assert eliminated[0][:3] == (runner.id, rival.id, "snake")


async def test_crossing_own_body_remains_safe(collision_room):
    room, eliminated = collision_room
    runner = snake("runner", 300, 300, body=[
        (305, 250), (305, 350), (250, 350), (250, 300), (300, 300),
    ])
    room.snakes = {runner.id: runner}

    await room._simulate(1 / 20)

    assert runner.alive
    assert eliminated == []


async def test_opening_protection_allows_contact_then_enables_eliminations(collision_room):
    room, eliminated = collision_room
    first = snake("first", 300, 300)
    second = snake("second", 340, 300, math.pi)
    room.snakes = {first.id: first, second.id: second}

    await room._simulate(1 / 20, allow_body_collisions=False)
    assert first.alive and second.alive
    assert eliminated == []

    await room._simulate(1 / 20, allow_body_collisions=True)
    assert not first.alive and not second.alive
    assert {victim for victim, _, _, _ in eliminated} == {first.id, second.id}
