"""Server-owned head-to-snake collision geometry in world coordinates."""

from dataclasses import dataclass
from math import floor
from collections.abc import Iterable, Sequence

Point = tuple[float, float]
# Match the solid face and body artwork, excluding the decorative glow/crown.
HEAD_RADIUS_SCALE = .72
BODY_RADIUS_SCALE = .60


@dataclass(frozen=True)
class SnakeCollider:
    id: str
    size: float
    body: Sequence[Point]
    previous_head: Point
    head: Point


def point_segment_distance_squared(point: Point, start: Point, end: Point) -> float:
    dx, dy = end[0] - start[0], end[1] - start[1]
    length_squared = dx * dx + dy * dy
    if not length_squared:
        return (point[0] - start[0]) ** 2 + (point[1] - start[1]) ** 2
    amount = max(0.0, min(1.0, ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / length_squared))
    return (point[0] - start[0] - amount * dx) ** 2 + (point[1] - start[1] - amount * dy) ** 2


def segment_distance_squared(start: Point, end: Point, other_start: Point, other_end: Point) -> float:
    dx, dy = end[0] - start[0], end[1] - start[1]
    other_dx, other_dy = other_end[0] - other_start[0], other_end[1] - other_start[1]
    cross = dx * other_dy - dy * other_dx
    if cross:
        offset_x, offset_y = other_start[0] - start[0], other_start[1] - start[1]
        amount = (offset_x * other_dy - offset_y * other_dx) / cross
        other_amount = (offset_x * dy - offset_y * dx) / cross
        if 0 <= amount <= 1 and 0 <= other_amount <= 1:
            return 0.0
    return min(
        point_segment_distance_squared(start, other_start, other_end),
        point_segment_distance_squared(end, other_start, other_end),
        point_segment_distance_squared(other_start, start, end),
        point_segment_distance_squared(other_end, start, end),
    )


def covered_cells(start: Point, end: Point, radius: float, cell_size: float):
    for cell_x in range(floor((min(start[0], end[0]) - radius) / cell_size),
                        floor((max(start[0], end[0]) + radius) / cell_size) + 1):
        for cell_y in range(floor((min(start[1], end[1]) - radius) / cell_size),
                            floor((max(start[1], end[1]) + radius) / cell_size) + 1):
            yield cell_x, cell_y


def find_head_collisions(snakes: Iterable[SnakeCollider], *, cell_size: float = 48) -> dict[str, str]:
    """Sweep each head across the full opponent trail, retaining simultaneous hits.

    Capsules cover continuous body segments, including the neck. A spatial grid
    indexes their full bounds, so thick snakes and cell-edge contacts cannot fall
    through gaps. Own-body and body-to-body contacts are deliberately ignored.
    """
    snakes = list(snakes)
    parts: list[tuple[str, Point, Point, float]] = []
    grid: dict[tuple[int, int], list[int]] = {}
    for snake in snakes:
        for start, end in zip(snake.body, snake.body[1:]):
            parts.append((snake.id, start, end, snake.size * BODY_RADIUS_SCALE))
        # The face is wider than the neck and remains solid even for a short trail.
        parts.append((snake.id, snake.head, snake.head, snake.size * HEAD_RADIUS_SCALE))
    for index, (_, start, end, radius) in enumerate(parts):
        for cell in covered_cells(start, end, radius, cell_size):
            grid.setdefault(cell, []).append(index)

    hits: dict[str, str] = {}
    for snake in snakes:
        head_radius = snake.size * HEAD_RADIUS_SCALE
        nearby = {
            index for cell in covered_cells(snake.previous_head, snake.head, head_radius, cell_size)
            for index in grid.get(cell, ())
        }
        closest: tuple[float, str] | None = None
        for index in nearby:
            other_id, start, end, radius = parts[index]
            if other_id == snake.id:
                continue
            distance = segment_distance_squared(snake.previous_head, snake.head, start, end)
            if distance <= (head_radius + radius) ** 2:
                candidate = (distance, other_id)
                if closest is None or candidate < closest:
                    closest = candidate
        if closest is not None:
            hits[snake.id] = closest[1]
    return hits
