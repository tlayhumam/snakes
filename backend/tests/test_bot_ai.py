from collections import deque
from dataclasses import fields
from math import cos, pi, remainder, sin, tau
from types import SimpleNamespace

import pytest

from app import game
from app.bots import BASE_SPEED, BotController, ObservedSnake, ObservedStar, observe_arena
from app.collisions import SnakeCollider, find_head_collisions


def snake(identifier, x, y, angle, *, body=None):
    trail = tuple((x - index * 7 * cos(angle), y - index * 7 * sin(angle)) for index in range(10, -1, -1))
    return ObservedSnake(identifier, x, y, angle, 19, trail if body is None else body)


def observe(snakes, stars=(), *, elapsed=6):
    return observe_arena(snakes, stars, width=1200, height=800, elapsed=elapsed)


def decide(bot, stage, actor, *, elapsed=6, collected=0, remaining=100, cashout_available=True):
    return bot.decide(
        stage, actor, collected_micros=collected, elapsed=elapsed, remaining=remaining,
        cashout_available=cashout_available,
    )


def move(actor, angle):
    x = actor.x + cos(angle) * BASE_SPEED / 20
    y = actor.y + sin(angle) * BASE_SPEED / 20
    return snake(actor.id, x, y, angle, body=(*actor.body, (x, y))[-42:])


def sweep(previous, current):
    return SnakeCollider(current.id, current.size, current.body, (previous.x, previous.y), (current.x, current.y))


@pytest.mark.parametrize("dodge", (False, True))
def test_side_cutoff_can_eliminate_actual_simulated_head_or_be_defeated_by_a_turn(dodge):
    actor = snake("bot", 500, 450, pi / 2)
    target = snake("human", 390, 492, 0)
    controller = BotController("attack-fixture")
    history = deque(maxlen=3)
    intents = []
    hits = {}
    for step in range(24):
        elapsed = 6 + step / 20
        history.append(observe((actor, target), elapsed=elapsed))
        decision = decide(controller, history[0], actor, elapsed=elapsed)
        intents.append(decision.intent)
        turn = -pi / 2 if dodge and step >= 2 else target.angle
        next_actor, next_target = move(actor, decision.angle), move(target, turn)
        hits = find_head_collisions((sweep(actor, next_actor), sweep(target, next_target)))
        if hits:
            break
        actor, target = next_actor, next_target

    assert intents[0] == "attack"
    if dodge:
        assert not hits
        assert intents[-1] != "attack"
    else:
        assert hits == {"human": "bot"}


def test_bot_aborts_cutoff_when_a_body_blocks_the_exit():
    actor = snake("bot", 500, 450, pi / 2)
    target = snake("human", 390, 492, 0)
    barrier = snake("third", 600, 520, 0, body=tuple((x, 520) for x in range(430, 601, 7)))
    assert decide(BotController("attack-fixture"), observe((actor, target)), actor).intent == "attack"
    decision = decide(BotController("attack-fixture"), observe((actor, target, barrier)), actor)

    assert decision.intent == "escape"
    assert decision.angle != actor.angle


def test_bot_does_not_tail_chase_an_equally_fast_player():
    actor = snake("bot", 250, 300, 0)
    faster_route = snake("human", 400, 300, 0)
    decision = decide(BotController("no-chase"), observe((actor, faster_route)), actor)
    assert decision.intent != "attack"


def test_bot_turns_away_from_a_wall_at_normal_speed_even_during_opening_grace():
    actor = snake("bot", 120, 100, pi)
    controller = BotController("wall")
    turn = decide(controller, observe((actor,), elapsed=2), actor, elapsed=2)
    assert 0 < abs(remainder(turn.angle - actor.angle, tau)) <= 3.8 / 20 + .000001
    for step in range(20):
        elapsed = 2 + step / 20
        turn = decide(controller, observe((actor,), elapsed=elapsed), actor, elapsed=elapsed)
        next_actor = move(actor, turn.angle)
        displacement = ((next_actor.x - actor.x) ** 2 + (next_actor.y - actor.y) ** 2) ** .5
        assert displacement == pytest.approx(BASE_SPEED / 20)
        actor = next_actor
        assert 10 <= actor.x <= 1190
        assert 10 <= actor.y <= 790


def test_impossible_escape_still_steers_under_normal_movement_rules():
    actor = snake("bot", 17, 100, pi)
    decision = decide(BotController("trapped"), observe((actor,)), actor)

    assert decision.intent == "escape"
    assert 0 <= decision.angle < tau
    assert move(actor, decision.angle).x <= 10.2


def test_unseen_targets_and_stars_and_private_player_state_do_not_affect_decisions():
    actor = snake("bot", 500, 450, pi / 2)
    seen = snake("human", 390, 492, 0)
    hidden = snake("hidden", 1100, 765, pi)
    stars = (ObservedStar("star", 500, 580),)
    controller_a, controller_b = BotController("fair"), BotController("fair")
    baseline = decide(controller_a, observe((actor, seen), stars), actor)
    altered = decide(controller_b, observe((hidden, actor, seen), (*stars, ObservedStar("hidden", 1, 1))), actor)

    assert baseline == altered
    # Wallet balances, user identities, pending inputs, and cash-out state are not observation inputs.
    assert {field.name for field in fields(ObservedSnake)} == {"id", "x", "y", "angle", "size", "body", "speed"}


def test_opening_grace_avoids_premature_attacks_and_bot_observes_its_own_trail_as_safe():
    actor = snake("bot", 500, 450, pi / 2)
    target = snake("human", 390, 492, 0)
    assert decide(BotController("attack-fixture"), observe((actor, target), elapsed=2), actor, elapsed=2).intent != "attack"
    own_trail_ahead = snake("bot", 500, 450, pi / 2, body=tuple((500, y) for y in range(450, 601, 7)))
    stars = (ObservedStar("reachable", 500, 525),)

    without_trail = decide(BotController("loot"), observe((actor,), stars), actor)
    with_trail = decide(BotController("loot"), observe((own_trail_ahead,), stars), own_trail_ahead)
    assert with_trail == without_trail
    assert with_trail.intent == "collect"


async def test_room_bot_anticipates_grace_end_with_an_earlier_observation(monkeypatch):
    clock = SimpleNamespace(now=104.7)
    monkeypatch.setattr(game, "time", SimpleNamespace(monotonic=lambda: clock.now, time=lambda: clock.now))
    monkeypatch.setattr(game.GameRoom, "_sync_hourly_coins", lambda room: None)
    room = game.GameRoom("grace-transition", 1, bot_fill_enabled=True)
    room.started_at = 100.0
    room.state = "running"
    actor = room._new_snake("bot", "Bot", None)
    actor.x, actor.y, actor.angle, actor.is_bot = 200, 200, 0, True
    actor.body = [(x, 200) for x in range(130, 201, 7)]
    blocker = room._new_snake("human", "Player", "player")
    blocker.x, blocker.y, blocker.angle = 280, 280, pi / 2
    blocker.body = [(280, y) for y in range(100, 281, 7)]
    room.snakes = {actor.id: actor, blocker.id: blocker}
    room._bot_controllers[actor.id] = BotController("grace")

    await room._simulate(0, allow_body_collisions=False)
    assert actor.angle == 0
    clock.now = 104.85
    await room._simulate(0, allow_body_collisions=False)

    assert clock.now - room.started_at < game.BODY_COLLISION_GRACE_SECONDS
    assert actor.alive and blocker.alive
    assert abs(remainder(actor.angle, tau)) > .1
    assert room._bot_controllers[actor.id]._intent != "attack"


def test_cashout_requires_earned_score_permission_and_a_clear_heading():
    actor = snake("bot", 200, 300, 0)
    observation = observe((actor,))
    result = decide(BotController("cashout"), observation, actor, collected=10_000)
    assert result.cashout_requested and result.intent == "cashout"
    assert result.angle == actor.angle
    assert not decide(BotController("cashout"), observation, actor).cashout_requested
    assert not decide(
        BotController("cashout"), observation, actor, collected=10_000, cashout_available=False,
    ).cashout_requested
    assert not decide(BotController("cashout"), observation, actor, collected=10_000, remaining=5).cashout_requested

    near_wall = snake("bot", 600, 300, 0)
    assert not decide(BotController("cashout"), observe((near_wall,)), near_wall, collected=10_000).cashout_requested

    # The observer sees this body even though the next one-second steering probe ends before it.
    crossing = snake("human", 430, 450, pi / 2, body=tuple((430, y) for y in range(260, 451, 7)))
    assert not decide(
        BotController("cashout"), observe((actor, crossing)), actor, collected=10_000,
    ).cashout_requested
