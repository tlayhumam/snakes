"""Local steering for server-controlled snakes.

The room supplies a shared delayed observation. A decision changes a bot's
heading or requests cash-out. Movement, collisions, and money belong to the room.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from math import cos, floor, hypot, sin, tau
from random import Random
from types import MappingProxyType
from typing import Literal

from .collisions import (
    BODY_RADIUS_SCALE, HEAD_RADIUS_SCALE, Point, covered_cells, point_segment_distance_squared,
    segment_distance_squared,
)


BASE_SPEED = 140.0
WALL_MARGIN = 10
BODY_GRACE_SECONDS = 5
CASHOUT_SECONDS = 5
VIEW_RADIUS = 300
CELL_SIZE = 64
SIM_STEP = .05
PROBE_STEP = .1
PROBE_STEPS = 10
TURN_SECONDS = .4
TURN_RATES = (0, -.7, .7, -1.5, 1.5, -2.5, 2.5, -3.8, 3.8)
SAFETY_PADDING = 4
STAR_RADIUS = 24
TRAIL_SECONDS = 41 * SIM_STEP

Intent = Literal["escape", "attack", "collect", "patrol", "cashout"]


@dataclass(frozen=True, slots=True)
class ObservedSnake:
    id: str
    x: float
    y: float
    angle: float
    size: float
    body: tuple[Point, ...]
    speed: float = BASE_SPEED


@dataclass(frozen=True, slots=True)
class ObservedStar:
    id: str
    x: float
    y: float


@dataclass(frozen=True, slots=True)
class _Capsule:
    owner: str
    start: Point
    end: Point
    radius: float


@dataclass(frozen=True, slots=True)
class ArenaObservation:
    snakes: tuple[ObservedSnake, ...]
    stars: tuple[ObservedStar, ...]
    width: float
    height: float
    elapsed: float
    body_collisions: bool
    _cells: Mapping[tuple[int, int], tuple[_Capsule, ...]]


@dataclass(frozen=True, slots=True)
class Decision:
    angle: float
    cashout_requested: bool
    intent: Intent


def observe_arena(
    snakes: Iterable[ObservedSnake], stars: Iterable[ObservedStar], *,
    width: float, height: float, elapsed: float, body_collisions: bool = True,
) -> ArenaObservation:
    """Index immutable body segments for every bot in a room.

    `body_collisions` describes the room rule. Rollouts apply the opening grace
    period using their projected simulation time, independent of the frame age.
    """
    snakes = tuple(snakes)
    cells: dict[tuple[int, int], list[_Capsule]] = {}
    for snake in snakes:
        body = snake.body
        parts = [
            _Capsule(snake.id, start, end, snake.size * BODY_RADIUS_SCALE)
            for start, end in zip(body, body[1:])
        ]
        head = (snake.x, snake.y)
        parts.append(_Capsule(snake.id, head, head, snake.size * HEAD_RADIUS_SCALE))
        for part in parts:
            for cell in covered_cells(part.start, part.end, part.radius, CELL_SIZE):
                cells.setdefault(cell, []).append(part)
    index = MappingProxyType({cell: tuple(parts) for cell, parts in cells.items()})
    return ArenaObservation(snakes, tuple(stars), width, height, elapsed, body_collisions, index)


@dataclass(frozen=True, slots=True)
class _Path:
    rate: float
    points: tuple[Point, ...]
    safe_steps: int
    exits: int
    wall_space: float


@dataclass(frozen=True, slots=True)
class _Target:
    snake: ObservedSnake
    straight: tuple[Point, ...]


def _move(point: Point, angle: float, distance: float) -> Point:
    return point[0] + cos(angle) * distance, point[1] + sin(angle) * distance


def _inside(point: Point, observation: ArenaObservation, margin: float) -> bool:
    return (
        margin <= point[0] <= observation.width - margin
        and margin <= point[1] <= observation.height - margin
    )


def _touches(start: Point, end: Point, other_start: Point, other_end: Point, radius: float) -> bool:
    # Most neighbouring grid capsules are still outside the swept segment's bounds.
    if (
        min(start[0], end[0]) > max(other_start[0], other_end[0]) + radius
        or max(start[0], end[0]) < min(other_start[0], other_end[0]) - radius
        or min(start[1], end[1]) > max(other_start[1], other_end[1]) + radius
        or max(start[1], end[1]) < min(other_start[1], other_end[1]) - radius
    ):
        return False
    return segment_distance_squared(start, end, other_start, other_end) <= radius * radius


def _body_threat(
    observation: ArenaObservation, actor_id: str, origin: Point, start: Point, end: Point, radius: float,
) -> bool:
    visited: set[int] = set()
    for cell in covered_cells(start, end, radius, CELL_SIZE):
        for part in observation._cells.get(cell, ()):
            if part.owner == actor_id or id(part) in visited:
                continue
            visited.add(id(part))
            if _touches(start, end, part.start, part.end, radius + part.radius):
                sight = VIEW_RADIUS + part.radius
                if point_segment_distance_squared(origin, part.start, part.end) <= sight * sight:
                    return True
    return False


def _visible_targets(observation: ArenaObservation, actor: ObservedSnake, age: float) -> tuple[_Target, ...]:
    nearby = [
        (hypot(snake.x - actor.x, snake.y - actor.y), snake.id, snake)
        for snake in observation.snakes if snake.id != actor.id
    ]
    visible = sorted(item for item in nearby if item[0] <= VIEW_RADIUS)[:6]
    return tuple(
        _Target(snake, tuple(
            _move((snake.x, snake.y), snake.angle, snake.speed * (age + step * PROBE_STEP))
            for step in range(PROBE_STEPS + 1)
        ))
        for _, _, snake in visible
    )


def _future_threat(
    before: Point, after: Point, head_radius: float, targets: tuple[_Target, ...], step: int,
) -> bool:
    for target in targets:
        current = target.straight[step]
        previous = target.straight[step - 1]
        if _touches(
            before, after, previous, current, head_radius + target.snake.size * HEAD_RADIUS_SCALE,
        ):
            return True
        # A nearby opponent may have drawn a new lethal segment after the delayed frame.
        if _touches(
            before, after, target.straight[0], previous, head_radius + target.snake.size * BODY_RADIUS_SCALE,
        ):
            return True
    return False


def _path(
    observation: ArenaObservation, actor: ObservedSnake, rate: float,
    targets: tuple[_Target, ...], elapsed: float,
) -> _Path:
    origin = (actor.x, actor.y)
    points = [origin]
    heading = actor.angle
    head_radius = actor.size * HEAD_RADIUS_SCALE + SAFETY_PADDING
    wall_space = 100.0
    for step in range(1, PROBE_STEPS + 1):
        turn = rate * PROBE_STEP if step <= round(TURN_SECONDS / PROBE_STEP) else 0
        before = points[-1]
        after = _move(before, heading + turn * .5, BASE_SPEED * PROBE_STEP)
        if not _inside(after, observation, WALL_MARGIN + SAFETY_PADDING):
            break
        step_elapsed = elapsed + step * PROBE_STEP
        if observation.body_collisions and step_elapsed >= BODY_GRACE_SECONDS and (
            _body_threat(observation, actor.id, origin, before, after, head_radius)
            or _future_threat(before, after, head_radius, targets, step)
        ):
            break
        heading += turn
        points.append(after)
        wall_space = min(wall_space, after[0], after[1], observation.width - after[0], observation.height - after[1])
    safe_steps = len(points) - 1
    endpoint = points[-1]
    exits = 0
    if safe_steps == PROBE_STEPS:
        exit_seconds = .28
        exit_elapsed = elapsed + PROBE_STEPS * PROBE_STEP + exit_seconds
        for offset in (-.72, 0, .72):
            ahead = _move(endpoint, heading + offset, BASE_SPEED * exit_seconds)
            if _inside(ahead, observation, WALL_MARGIN + SAFETY_PADDING) and (
                not observation.body_collisions or exit_elapsed < BODY_GRACE_SECONDS
                or not _body_threat(observation, actor.id, origin, endpoint, ahead, head_radius)
            ):
                exits += 1
    return _Path(rate, tuple(points), safe_steps, exits, wall_space)


def _crossing(path: _Path, actor: ObservedSnake, target: ObservedSnake, response: tuple[Point, ...]) -> int:
    """Return a trail-hit step, zero for a miss, or -1 for a projected head trade."""
    trail_radius = actor.size * BODY_RADIUS_SCALE + target.size * HEAD_RADIUS_SCALE
    head_radius = (actor.size + target.size) * HEAD_RADIUS_SCALE + SAFETY_PADDING
    for step in range(1, min(len(response), len(path.points))):
        before, after = response[step - 1], response[step]
        if _touches(path.points[step - 1], path.points[step], before, after, head_radius):
            return -1
        # A crossing needs at least two older samples between the collision and the bot's head.
        earliest = max(1, step - floor(TRAIL_SECONDS / PROBE_STEP))
        for laid in range(earliest, step - 1):
            if _touches(path.points[laid - 1], path.points[laid], before, after, trail_radius):
                return step
    return 0


def _turning_response(target: _Target, direction: int) -> tuple[Point, ...]:
    heading = target.snake.angle
    points = [target.straight[0]]
    for step in range(PROBE_STEPS):
        turn = direction * .19 if step < 4 else 0
        points.append(_move(points[-1], heading + turn * .5, target.snake.speed * PROBE_STEP))
        heading += turn
    return tuple(points)


def _intercept(path: _Path, target: _Target) -> float:
    """Prefer a lead ahead of visible motion, never an equal-speed tail chase."""
    origin = path.points[0]
    for step in (8, 10, 6):
        goal = target.straight[step]
        approach = (step - 2) * PROBE_STEP
        direct = hypot(goal[0] - origin[0], goal[1] - origin[1])
        if direct > BASE_SPEED * approach + 8:
            continue
        towards = path.points[step - 2]
        distance = hypot(goal[0] - towards[0], goal[1] - towards[1])
        if distance < 43 and distance + 18 < direct:
            return (43 - distance) * .8
    return 0


class BotController:
    """Staggered tactical decisions and a bounded turn each simulation tick."""

    def __init__(self, seed: str):
        self._random = Random(seed)
        self._next_decision = self._random.uniform(0, .17)
        self._next_cashout_check = 0.0
        self._turn_until = 0.0
        self._rate = 0.0
        self._intent: Intent = "patrol"
        self._patrol_side = self._random.choice((-1, 1))
        self._cashout_target = self._random.randint(4_000, 8_000)
        self._target_id: str | None = None

    def decide(
        self, observation: ArenaObservation, actor: ObservedSnake, *,
        collected_micros: int, elapsed: float, remaining: float, cashout_available: bool,
    ) -> Decision:
        if elapsed < self._next_decision:
            return Decision(self._steering(actor.angle, elapsed), False, self._intent)

        self._next_decision = elapsed + self._random.uniform(.15, .25)
        age = min(.25, max(0.0, elapsed - observation.elapsed))
        targets = _visible_targets(observation, actor, age)
        paths = [_path(observation, actor, rate, targets, elapsed) for rate in TURN_RATES]
        straight = paths[0]
        if self._wants_cashout(
            observation, straight, actor, collected_micros, elapsed, remaining, cashout_available,
        ):
            self._intent = "cashout"
            self._rate = 0
            return Decision(actor.angle, True, self._intent)

        path, self._intent = self._choose(observation, paths, actor, targets, elapsed)
        self._rate = path.rate
        self._turn_until = elapsed + TURN_SECONDS
        return Decision(self._steering(actor.angle, elapsed), False, self._intent)

    def _steering(self, angle: float, elapsed: float) -> float:
        turn_time = min(SIM_STEP, max(0.0, self._turn_until - elapsed))
        return (angle + self._rate * turn_time) % tau

    def _wants_cashout(
        self, observation: ArenaObservation, straight: _Path, actor: ObservedSnake, collected: int,
        elapsed: float, remaining: float, available: bool,
    ) -> bool:
        if not available or remaining <= CASHOUT_SECONDS or collected <= 0 or elapsed < self._next_cashout_check:
            return False
        self._next_cashout_check = elapsed + self._random.uniform(.75, 1.35)
        urgency = min(1.0, max(0.0, (remaining - CASHOUT_SECONDS) / 30))
        if collected < self._cashout_target * urgency:
            return False
        origin = (actor.x, actor.y)
        endpoint = _move(origin, actor.angle, BASE_SPEED * CASHOUT_SECONDS)
        # A visible straight corridor and known walls are checkable. Opponents further
        # along the five-second route may move in or out while the bot is locked.
        if straight.safe_steps != PROBE_STEPS or not _inside(endpoint, observation, WALL_MARGIN + SAFETY_PADDING):
            return False
        visible_end = _move(origin, actor.angle, VIEW_RADIUS)
        return not _body_threat(
            observation, actor.id, origin, origin, visible_end, actor.size * HEAD_RADIUS_SCALE + SAFETY_PADDING,
        )

    def _choose(
        self, observation: ArenaObservation, paths: list[_Path], actor: ObservedSnake,
        targets: tuple[_Target, ...], elapsed: float,
    ) -> tuple[_Path, Intent]:
        safe = [path for path in paths if path.safe_steps == PROBE_STEPS and path.exits]
        if not safe:
            self._target_id = None
            escape = max(paths, key=lambda path: (path.safe_steps, path.exits, path.wall_space, -abs(path.rate)))
            return escape, "escape"

        if observation.body_collisions and elapsed >= BODY_GRACE_SECONDS:
            attacking = self._attack(observation, safe, actor, targets)
            if attacking is not None:
                return attacking, "attack"

        self._target_id = None
        if elapsed >= BODY_GRACE_SECONDS:
            stars = sorted(
                (distance, star.id, star)
                for star in observation.stars
                if (distance := hypot(star.x - actor.x, star.y - actor.y)) <= VIEW_RADIUS
            )[:5]
            collecting = [
                (score, path)
                for path in safe
                if (score := self._loot_score(path, stars)) > 0
            ]
            if collecting:
                _, path = max(collecting, key=lambda choice: (choice[0], self._safety_score(choice[1])))
                return path, "collect"

        # Persistent gentle turns create variation without per-frame heading jitter.
        if self._random.random() < .045:
            self._patrol_side *= -1
        patrol = max(
            safe,
            key=lambda path: self._safety_score(path) - 3 * abs(path.rate - .7 * self._patrol_side),
        )
        return patrol, "patrol"

    def _safety_score(self, path: _Path) -> float:
        return 2 * path.exits + .12 * path.wall_space - 1.1 * abs(path.rate - self._rate)

    @staticmethod
    def _loot_score(path: _Path, stars: list[tuple[float, str, ObservedStar]]) -> float:
        score = 0.0
        for distance, _, star in stars:
            arrival = next(
                (step for step, point in enumerate(path.points) if hypot(point[0] - star.x, point[1] - star.y) <= STAR_RADIUS),
                None,
            )
            if arrival is not None:
                score = max(score, 38 - 2 * arrival)
            else:
                end = path.points[-1]
                improvement = distance - hypot(end[0] - star.x, end[1] - star.y)
                if improvement > 35:
                    score = max(score, min(18, improvement / 10))
        return score

    def _attack(
        self, observation: ArenaObservation, safe: list[_Path], actor: ObservedSnake, targets: tuple[_Target, ...],
    ) -> _Path | None:
        # Skip targets whose visible movement or position leaves no reachable side approach.
        targets = tuple(sorted(
            targets,
            key=lambda target: (
                target.snake.id != self._target_id,
                hypot(target.snake.x - actor.x, target.snake.y - actor.y),
                target.snake.id,
            ),
        )[:2])
        direct: list[tuple[float, _Path, _Target]] = []
        pressure: list[tuple[float, _Path, _Target]] = []
        for target in targets:
            target_head = target.straight[0]
            target_forward = (cos(target.snake.angle), sin(target.snake.angle))
            lead = (actor.x - target_head[0]) * target_forward[0] + (actor.y - target_head[1]) * target_forward[1]
            if lead < -28 and target.snake.speed >= BASE_SPEED * .95:
                continue
            near_wall = min(
                target_head[0], target_head[1], observation.width - target_head[0], observation.height - target_head[1],
            ) < 120
            for path in safe:
                intercept = _crossing(path, actor, target.snake, target.straight)
                earlier_target = target.snake.id == self._target_id
                if intercept > 0:
                    crossing = target.straight[intercept]
                    if _inside(crossing, observation, WALL_MARGIN):
                        direct.append((
                            42 - intercept + self._safety_score(path) + 2 * near_wall + 3 * earlier_target,
                            path, target,
                        ))
                elif intercept == 0:
                    approach = _intercept(path, target)
                    if approach > 7:
                        pressure.append((
                            approach + self._safety_score(path) + 2 * near_wall + 3 * earlier_target, path, target,
                        ))
        if direct:
            # Only the strongest candidates receive two additional, plausible target rollouts.
            finalists = []
            for score, path, target in sorted(direct, key=lambda option: option[0], reverse=True)[:2]:
                responses = [
                    _crossing(path, actor, target.snake, _turning_response(target, side))
                    for side in (-1, 1)
                ]
                if responses != [-1, -1]:
                    response_score = 4 * sum(result > 0 for result in responses) - 12 * responses.count(-1)
                    finalists.append((score + response_score, path, target))
            if finalists:
                _, selected, target = max(finalists, key=lambda option: option[0])
                self._target_id = target.snake.id
                return selected
        if pressure:
            _, selected, target = max(pressure, key=lambda option: option[0])
            self._target_id = target.snake.id
            return selected
        return None
