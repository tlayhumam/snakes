from __future__ import annotations

import asyncio
import json
import logging
import math
import random
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone

from fastapi import HTTPException, WebSocket, WebSocketDisconnect
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .collisions import SnakeCollider, find_head_collisions
from .bots import BotController, ObservedSnake, ObservedStar, observe_arena
from .config import configured_bot_fill, configured_min_round_players, get_settings
from .database import SessionLocal
from .domain import EntrySplit, split_star_value
from .economy import (
    ARENA_POWER_PRICES_MICROS, bank_round_progress, purchase_arena_power, record_star_drop,
    reserve_bot_entry, reserve_entry, settle_bot_outcome, settle_cashout, settle_round_fund, settle_round_survivor,
)
from .models import AppSetting, LedgerEntry, Participant, Round, SnakeProfile, Tier, User, Wallet
from .transactions import run_transaction
from .round_recovery import void_interrupted_round
from .voice import manager as voice_manager

# Double the previous map area while keeping the 7:4 landscape shape.
ARENA_WIDTH = 2380
ARENA_HEIGHT = 1360
CELL = 48
BASE_SPEED = 140
BOOST_SPEED = 215
BOOST_SECONDS = 5
BODY_COLLISION_GRACE_SECONDS = 5
LAST_SURVIVOR_COLLECTION_SECONDS = 10
CASHOUT_SECONDS = 5
BOT_MATCHMAKING_SECONDS = 15
BOT_OBSERVATION_SECONDS = .10
WALL_MARGIN = 10
SNK_COIN_MICROS = 30_000
STAR_COUNT = 8
DISCONNECT_GRACE_SECONDS = 5
SPAWN_COLUMNS = 7
SPAWN_ROWS = 5
STARTING_SEGMENTS = 28
SPAWN_RADIUS = 55
SPAWN_SPACING = 5.35
logger = logging.getLogger(__name__)


class InsufficientEntrants(Exception):
    """Abort the entry reservations while leaving eligible players in the queue."""

    def __init__(self, rejected: dict[str, str], duration: int):
        super().__init__("The eligible queue is below the round minimum")
        self.rejected = rejected
        self.duration = duration


@dataclass(frozen=True)
class QueuedPlayer:
    id: str
    user_id: str


@dataclass(frozen=True)
class MatchmakingPolicy:
    minimum: int
    bot_fill_enabled: bool


@dataclass
class SnakeState:
    id: str
    name: str
    user_id: str | None
    x: float
    y: float
    angle: float
    color: str
    accent: str = "#ffc65c"
    pattern: str = "bands"
    body: list[tuple[float, float]] = field(default_factory=list)
    is_bot: bool = False
    alive: bool = True
    kills: int = 0
    earnings_micros: int = 0
    bonus_earnings_micros: int = 0
    bounty_micros: int = 0
    bonus_bounty_micros: int = 0
    round_score_micros: int = 0
    bonus_round_score_micros: int = 0
    collected_stars: int = 0
    collected_snk_coins: int = 0
    speed_active_until: float = 0.0
    held_speed_request_id: str | None = None
    magnet_active_until: float = 0.0
    camera_active: bool = False
    last_sequence: int = 0
    death_reason: str | None = None
    cashout_request_id: str | None = None
    cashout_deadline: float | None = None
    cashout_event: dict | None = None
    cashed_out: bool = False


@dataclass
class Pickup:
    id: str
    kind: str
    x: float
    y: float
    value_micros: int
    expires_at: float | None = None
    bonus_value_micros: int = 0


@dataclass
class EventDelivery:
    events: deque[dict]
    task: asyncio.Task[None]
    latest_snapshot: str | None = None
    allow_snapshot: bool = True


class GameRoom:
    def __init__(
        self, round_id: str, tier_cents: int, minimum: int | None = None, *, cash_star_rewards: bool = True,
        bot_fill_enabled: bool = False,
    ):
        self.round_id = round_id
        self.mode = "live" if get_settings().live_payments_enabled else "demo"
        self.tier_cents = tier_cents
        self.cash_star_rewards = cash_star_rewards
        self.state = "waiting"
        self.capacity = get_settings().round_capacity
        self.minimum = min(self.capacity, minimum if minimum is not None else configured_min_round_players(None))
        self.bot_fill_enabled = bot_fill_enabled and tier_cents == 1 and cash_star_rewards
        self._bot_seats = tuple(
            (str(uuid.uuid5(uuid.NAMESPACE_URL, f"snakes:bot:{round_id}:{index}")), f"آلي {index + 1:02d}")
            for index in range(self.capacity - 1)
        )
        self._bot_controllers: dict[str, BotController] = {}
        self._bot_observations: deque = deque(maxlen=6)
        self._bot_observation_at = 0.0
        self.queued: dict[str, QueuedPlayer] = {}
        self.snakes: dict[str, SnakeState] = {}
        self.websockets: dict[str, WebSocket] = {}
        self._snapshot_sends: dict[WebSocket, asyncio.Task[None]] = {}
        self._event_deliveries: dict[WebSocket, EventDelivery] = {}
        self.queue_task: asyncio.Task | None = None
        self.game_task: asyncio.Task | None = None
        self.disconnect_tasks: dict[str, asyncio.Task] = {}
        self.queue_deadline: float | None = None
        self.queue_changed = asyncio.Event()
        self.duration = get_settings().round_duration_seconds
        self.started_at = 0.0
        self.collection_deadline: float | None = None
        self.collection_survivor_id: str | None = None
        self.winner_id: str | None = None
        self.pickups: dict[str, Pickup] = {}
        self.last_coin_hour: int | None = None
        self._pending_deaths: set[str] = set()
        self._lock = asyncio.Lock()
        cell_width, cell_height = ARENA_WIDTH / SPAWN_COLUMNS, ARENA_HEIGHT / SPAWN_ROWS
        self._spawn_centers = [
            ((column + .5) * cell_width, (row + .5) * cell_height)
            for row in range(SPAWN_ROWS)
            for column in range(SPAWN_COLUMNS)
        ]
        random.shuffle(self._spawn_centers)

    def _update_queue_clock(self) -> None:
        threshold = 1 if self.bot_fill_enabled else self.minimum
        if len(self.queued) < threshold:
            self.queue_deadline = None
        elif self.queue_deadline is None:
            seconds = BOT_MATCHMAKING_SECONDS if self.bot_fill_enabled else get_settings().matchmaking_seconds
            self.queue_deadline = time.monotonic() + seconds
        self.queue_changed.set()

    async def enqueue(self, websocket: WebSocket, player: QueuedPlayer) -> bool:
        async with self._lock:
            if self.state != "waiting" or len(self.queued) >= self.capacity:
                return False
            self.queued[player.id] = player
            self.websockets[player.id] = websocket
            self._update_queue_clock()
            if not self.queue_task:
                self.queue_task = asyncio.create_task(self._countdown())
        return True

    async def cancel(self, participant_id: str, *, notify: bool = True) -> bool:
        async with self._lock:
            if self.state != "waiting" or participant_id not in self.queued:
                return False
            self.queued.pop(participant_id)
            websocket = self.websockets.pop(participant_id, None)
            voice_manager.revoke(self.round_id, participant_id)
            if not self.queued:
                self.state = "cancelled"
            self._update_queue_clock()
        if notify and websocket:
            await self._send(websocket, {"type": "queue.cancelled", "round_id": self.round_id})
        return True

    def _new_snake(self, pid: str, name: str, user_id: str | None) -> SnakeState:
        center_x, center_y = self._spawn_centers.pop()
        wall_distance = min(center_x, ARENA_WIDTH - center_x, center_y, ARENA_HEIGHT - center_y)
        opening_travel = BASE_SPEED * BODY_COLLISION_GRACE_SECONDS
        if wall_distance < WALL_MARGIN + SPAWN_RADIUS + opening_travel:
            angle = math.atan2(ARENA_HEIGHT / 2 - center_y, ARENA_WIDTH / 2 - center_x)
            angle += random.uniform(-math.pi / 12, math.pi / 12)
        else:
            angle = random.uniform(-math.pi, math.pi)
        opening_x = center_x + opening_travel * math.cos(angle)
        opening_y = center_y + opening_travel * math.sin(angle)
        safety_margin = WALL_MARGIN + SPAWN_RADIUS
        if not (
            safety_margin < opening_x < ARENA_WIDTH - safety_margin
            and safety_margin < opening_y < ARENA_HEIGHT - safety_margin
        ):
            # Cross the longer dimension when aiming at the center would reach a wall too soon.
            horizontal = 1 if center_x < ARENA_WIDTH / 2 else -1
            vertical = .125 if center_y < ARENA_HEIGHT / 2 else -.125
            angle = math.atan2(vertical, horizontal)
        turn = random.choice((-1, 1))
        end_angle = angle - turn * math.pi / 2
        sweep_per_segment = turn * SPAWN_SPACING / SPAWN_RADIUS
        # A curved tail stays in its own spawn cell and meets the moving head
        # at a tangent, so the first simulation step continues the same path.
        body = [
            (
                center_x + SPAWN_RADIUS * math.cos(end_angle - index * sweep_per_segment),
                center_y + SPAWN_RADIUS * math.sin(end_angle - index * sweep_per_segment),
            )
            for index in range(STARTING_SEGMENTS - 1, -1, -1)
        ]
        x, y = body[-1]
        return SnakeState(
            id=pid, name=name, user_id=user_id,
            x=x, y=y, angle=angle % math.tau,
            color="#ffc238", accent="#fff4d1", pattern="dots", body=body,
            bounty_micros=EntrySplit.for_tier(self.tier_cents).bounty_micros,
        )

    async def _countdown(self) -> None:
        while self.state == "waiting":
            self.queue_changed.clear()
            remaining = None if self.queue_deadline is None else max(0, self.queue_deadline - time.monotonic())
            await self.broadcast({
                "type": "queue.status", "round_id": self.round_id,
                "players": len(self.queued), "minimum": self.minimum, "capacity": self.capacity,
                "human_players": len(self.queued), "bot_players": 0,
                "expected_bot_players": max(0, self.minimum - len(self.queued)) if self.bot_fill_enabled else 0,
                "bot_fill_enabled": self.bot_fill_enabled,
                "starts_in": None if remaining is None else math.ceil(remaining), "mode": self.mode,
            }, include_participant=True)
            if remaining == 0 or len(self.queued) >= self.capacity:
                await self._start()
                continue
            try:
                await asyncio.wait_for(self.queue_changed.wait(), None if remaining is None else min(remaining, 1))
            except TimeoutError:
                pass

    async def _start(self) -> None:
        async with self._lock:
            threshold = 1 if self.bot_fill_enabled else self.minimum
            if self.state != "waiting" or len(self.queued) < threshold or self.queue_deadline is None:
                return
            if len(self.queued) < self.capacity and time.monotonic() < self.queue_deadline:
                # A seat opened while the last full-queue update was in flight.
                self.queue_changed.set()
                return
            self.state = "starting"
            entrants = sorted(self.queued.values(), key=lambda player: player.user_id)
            try:
                accepted, rejected, duration = await run_transaction(
                    lambda db: self._reserve_entrants(db, entrants)
                )
            except InsufficientEntrants as blocked:
                # The session was closed without committing any round or entry records.
                accepted = []
                rejected = blocked.rejected
                duration = blocked.duration
            except Exception:
                logger.exception("Could not start round %s", self.round_id)
                self.state = "cancelled"
                accepted = []
                duration = self.duration
                rejected = {player.id: "تعذّر بدء الجولة. حاول مجدداً." for player in entrants}

            balances = {}
            snake_designs = {}
            for participant, profile, balance_micros, bonus_balance_micros in accepted:
                snake = self._new_snake(participant.id, participant.display_name, participant.user_id)
                snake.is_bot = getattr(participant, "is_bot", False)
                snake.bounty_micros = participant.bounty_micros
                snake.bonus_bounty_micros = 0 if self.cash_star_rewards else participant.bonus_bounty_micros
                if profile:
                    snake.color = profile.primary_color
                    snake.accent = profile.secondary_color
                    snake.pattern = profile.pattern
                    if profile.design is not None:
                        snake_designs[snake.id] = profile.design
                self.snakes[snake.id] = snake
                if snake.is_bot:
                    colors = ("#3edc8e", "#58baff", "#d06aff", "#ff7765", "#ffb83d")
                    snake.color = colors[len(self._bot_controllers) % len(colors)]
                    self._bot_controllers[snake.id] = BotController(f"{self.round_id}:{snake.id}")
                else:
                    balances[snake.id] = {
                        "balance_micros": balance_micros, "bonus_balance_micros": bonus_balance_micros,
                    }
            rejected_sockets = [
                (self.websockets.pop(player_id, None), message) for player_id, message in rejected.items()
            ]
            for player_id in rejected:
                self.queued.pop(player_id, None)
                voice_manager.revoke(self.round_id, player_id)
            self.duration = duration
            human_players = sum(not snake.is_bot for snake in self.snakes.values())
            if human_players:
                self.queued.clear()
                self.state = "running"
            else:
                self.state = "waiting" if self.queued else "cancelled"
                self.queue_deadline = None
                self._update_queue_clock()

        await asyncio.gather(*(
            self._reject_entry(websocket, message)
            for websocket, message in rejected_sockets if websocket is not None
        ))
        if not human_players:
            return
        start_event = {
            "type": "match.start", "round_id": self.round_id, "duration": self.duration,
            "players": len(self.snakes), "human_players": human_players,
            "bot_players": len(self.snakes) - human_players, "bot_fill_enabled": self.bot_fill_enabled,
            "mode": self.mode,
            "cash_star_rewards": self.cash_star_rewards,
            "arena_width": ARENA_WIDTH, "arena_height": ARENA_HEIGHT,
            "body_collision_grace_seconds": BODY_COLLISION_GRACE_SECONDS,
            "cashout_duration_seconds": CASHOUT_SECONDS,
            "power_prices_micros": ARENA_POWER_PRICES_MICROS,
            "snake_designs": snake_designs,
        }
        await asyncio.gather(*(
            self._send(websocket, {**start_event, "participant_id": pid, **balances[pid]})
            for pid, websocket in tuple(self.websockets.items()) if pid in balances
        ))
        self._queue_snapshot(0)
        self.started_at = time.monotonic()
        self.game_task = asyncio.create_task(self._game_loop())

    async def _reserve_entrants(
        self, db: AsyncSession, entrants: list[QueuedPlayer],
    ) -> tuple[list[tuple[Participant, SnakeProfile | None, int, int]], dict[str, str], int]:
        configured = await db.get(AppSetting, "core")
        runtime = configured.value if configured and isinstance(configured.value, dict) else {}
        configured_duration = runtime.get("round_duration_seconds")
        duration = self.duration
        if isinstance(configured_duration, int) and 60 <= configured_duration <= 1800:
            duration = configured_duration
        row = Round(
            id=self.round_id, tier_cents=self.tier_cents, duration_seconds=duration, mode=self.mode,
            cash_star_rewards=self.cash_star_rewards,
        )
        db.add(row)
        await db.flush()
        accepted = []
        rejected = {}
        for player in entrants:
            user = await db.get(User, player.user_id)
            if not user:
                rejected[player.id] = "الحساب غير متاح"
                continue
            try:
                participant = await reserve_entry(
                    db, user, self.round_id, self.tier_cents, participant_id=player.id,
                )
            except HTTPException as error:
                rejected[player.id] = str(error.detail)
                continue
            wallet = await db.get(Wallet, player.user_id)
            profile = await db.get(SnakeProfile, player.user_id)
            accepted.append((participant, profile, wallet.balance_micros, wallet.bonus_balance_micros))
        threshold = 1 if self.bot_fill_enabled else self.minimum
        if len(accepted) < threshold:
            raise InsufficientEntrants(rejected, duration)
        if self.bot_fill_enabled:
            for participant_id, display_name in self._bot_seats[:max(0, self.minimum - len(accepted))]:
                bot = await reserve_bot_entry(
                    db, self.round_id, self.tier_cents, participant_id=participant_id, display_name=display_name,
                )
                accepted.append((bot, None, 0, 0))
        row.state = "running"
        row.started_at = datetime.now(timezone.utc)
        return accepted, rejected, duration

    def input(self, participant_id: str, angle: float, sequence: int) -> None:
        snake = self.snakes.get(participant_id)
        if (self.state == "running" and snake and not snake.is_bot and snake.alive and snake.cashout_deadline is None
            and math.isfinite(angle) and sequence > snake.last_sequence):
            snake.angle = angle % math.tau; snake.last_sequence = sequence

    def _remaining_players(self, *, exclude_pending: bool = False) -> int:
        return sum(
            snake.alive and (not exclude_pending or snake.id not in self._pending_deaths)
            for snake in self.snakes.values()
        )

    def _cashout_open(self, elapsed: float) -> bool:
        return (
            self.state == "running"
            and BODY_COLLISION_GRACE_SECONDS <= elapsed < self.duration - CASHOUT_SECONDS
            and self._remaining_players(exclude_pending=True) > 1
        )

    async def request_cashout(self, participant_id: str, request_id: str) -> dict:
        async with self._lock:
            snake = self.snakes.get(participant_id)
            now = time.monotonic()
            if snake and snake.cashout_request_id == request_id:
                if snake.cashout_event:
                    return snake.cashout_event
                return self._cashout_started(snake, now)
            if (
                not snake or not snake.alive or snake.round_score_micros <= 0
                or not self.started_at or not self._cashout_open(now - self.started_at)
                or snake.id in self._pending_deaths or snake.cashout_request_id is not None
            ):
                raise HTTPException(409, "لا يمكنك سحب قيمة الأفعى الآن")
            snake.cashout_request_id = request_id
            snake.cashout_deadline = now + CASHOUT_SECONDS
            return self._cashout_started(snake, now)

    @staticmethod
    def _cashout_started(snake: SnakeState, now: float) -> dict:
        return {
            "type": "cashout.started", "request_id": snake.cashout_request_id, "duration_seconds": CASHOUT_SECONDS,
            "remaining_seconds": max(0, (snake.cashout_deadline or now) - now),
        }

    async def _complete_cashouts(self, now: float) -> None:
        due = [
            snake for snake in self.snakes.values()
            if snake.alive and snake.cashout_deadline is not None and snake.cashout_deadline <= now
        ]
        if not due:
            return
        async with self._lock:
            if self.state != "running":
                return
            for snake in due:
                if not snake.alive:
                    continue
                if snake.is_bot:
                    await run_transaction(lambda db: settle_bot_outcome(
                        db, snake.id, state="cashed_out", stars=snake.collected_stars, kills=snake.kills,
                    ))
                    snake.alive = False
                    snake.cashed_out = True
                    snake.cashout_deadline = None
                    # The funded value remains in the single residual fund pool.
                    snake.round_score_micros = snake.bonus_round_score_micros = 0
                    snake.earnings_micros = snake.bonus_earnings_micros = 0
                    continue
                receipt = await run_transaction(lambda db: settle_cashout(
                    db, snake.id, snake.round_score_micros, snake.collected_stars, snake.collected_snk_coins, snake.kills,
                    bonus_round_score_micros=snake.bonus_round_score_micros,
                ))
                snake.alive = False
                snake.cashed_out = True
                snake.cashout_deadline = None
                snake.earnings_micros = receipt.earnings_micros
                snake.bonus_earnings_micros = receipt.bonus_payout_micros
                voice_manager.revoke(self.round_id, snake.id)
                player = next(entry for entry in self.standings() if entry["participant_id"] == snake.id)
                snake.cashout_event = {
                    "type": "cashout.complete", "request_id": snake.cashout_request_id,
                    "player": player, "payout_micros": receipt.payout_micros,
                    "bonus_payout_micros": receipt.bonus_payout_micros,
                    "balance_micros": receipt.balance_micros, "bonus_balance_micros": receipt.bonus_balance_micros,
                    "permanent_score_micros": receipt.permanent_score_micros,
                }
                if websocket := self.websockets.get(snake.id):
                    self._queue_event(websocket, snake.cashout_event)

    async def activate_power(
        self, participant_id: str, code: str, request_id: str, *, held: bool,
    ) -> tuple[bool, int | None, int | None]:
        async with self._lock:
            snake = self.snakes.get(participant_id)
            now = time.monotonic()
            if (self.state != "running" or not snake or not snake.alive
                or snake.is_bot or snake.cashout_deadline is not None or snake.id in self._pending_deaths
                or self._remaining_players(exclude_pending=True) <= 1
                or (self.started_at and now - self.started_at >= self.duration)):
                raise HTTPException(409, "لا يمكنك استخدام الميزة الآن")
            if code not in ARENA_POWER_PRICES_MICROS or (held and code != "speed"):
                raise HTTPException(404, "الميزة غير متاحة")
            if (code == "speed" and snake.speed_active_until > now) or (
                code == "magnet" and snake.magnet_active_until > now
            ) or (code == "camera" and snake.camera_active):
                return False, None, None

            charged, balance_micros, bonus_balance_micros = await run_transaction(lambda db: purchase_arena_power(
                db, user_id=snake.user_id, round_id=self.round_id, participant_id=snake.id,
                item_code=code, request_id=request_id,
            ))
            if not charged:
                return False, balance_micros, bonus_balance_micros
            if code == "speed":
                snake.speed_active_until = time.monotonic() + BOOST_SECONDS
                snake.held_speed_request_id = request_id if held else None
            elif code == "magnet":
                snake.magnet_active_until = time.monotonic() + 8
            elif code == "camera":
                snake.camera_active = True
            return True, balance_micros, bonus_balance_micros

    def release_power(self, participant_id: str, code: str, request_id: str | None) -> None:
        snake = self.snakes.get(participant_id)
        if not snake or snake.cashout_deadline is not None:
            return
        if code == "speed" and request_id is not None and request_id == snake.held_speed_request_id:
            snake.speed_active_until = 0.0
            snake.held_speed_request_id = None
        elif code == "camera":
            snake.camera_active = False

    def _last_survivor_ends_round(self, now: float | None = None) -> bool:
        survivors = [snake for snake in self.snakes.values() if snake.alive]
        if not any(not snake.is_bot for snake in survivors):
            return True
        if len(survivors) != 1 or survivors[0].cashout_deadline is not None:
            return False
        now = time.monotonic() if now is None else now
        if self.collection_deadline is None:
            self.collection_survivor_id = survivors[0].id
            self.collection_deadline = now + LAST_SURVIVOR_COLLECTION_SECONDS
        return now >= self.collection_deadline

    async def _game_loop(self) -> None:
        tick = 0
        step = 1 / 20
        try:
            while self.state == "running":
                before = time.monotonic()
                elapsed = before - self.started_at
                if elapsed >= self.duration and self.collection_deadline is None:
                    await self._complete_cashouts(self.started_at + self.duration)
                    await self.finish(time_expired=True)
                    return
                had_collection = self.collection_deadline is not None
                if self._last_survivor_ends_round(before):
                    break
                if not had_collection and self.collection_deadline is not None:
                    self._queue_snapshot(elapsed)
                deadline = self.collection_deadline or self.started_at + self.duration
                movement_step = min(step, max(0.0, deadline - before))
                await self._simulate(movement_step, allow_body_collisions=elapsed >= BODY_COLLISION_GRACE_SECONDS)
                # Resolve all collisions in the tick before approving departures or declaring a survivor.
                await self._complete_cashouts(before)
                had_collection = self.collection_deadline is not None
                if self._last_survivor_ends_round():
                    break
                if not had_collection and self.collection_deadline is not None:
                    self._queue_snapshot(time.monotonic() - self.started_at)
                tick += 1
                if tick % 2 == 0:
                    self._queue_snapshot(elapsed)
                now = time.monotonic()
                deadline = self.collection_deadline or self.started_at + self.duration
                await asyncio.sleep(max(0, min(step - (now - before), deadline - now)))
            await self.finish()
        except Exception:
            logger.exception("Could not run or settle round %s", self.round_id)
            self.state = "failed"
            voice_manager.close_room(self.round_id)
            try:
                await run_transaction(lambda db: void_interrupted_round(db, self.round_id))
            except Exception:
                logger.exception("Could not reconcile interrupted round %s", self.round_id)
            await self.broadcast({
                "type": "error", "code": "round_failed", "message": "تعذّرت متابعة الجولة",
            })
        finally:
            sends = [*self._snapshot_sends.values(), *(delivery.task for delivery in self._event_deliveries.values())]
            self._snapshot_sends.clear()
            self._event_deliveries.clear()
            for send in sends:
                send.cancel()
            await asyncio.gather(*sends, return_exceptions=True)

    @staticmethod
    def _observed_snake(snake: SnakeState, now: float) -> ObservedSnake:
        return ObservedSnake(
            snake.id, snake.x, snake.y, snake.angle, GameRoom._snake_size(snake), tuple(snake.body),
            BOOST_SPEED if snake.speed_active_until > now else BASE_SPEED,
        )

    async def _drive_bots(self, now: float) -> None:
        if not self._bot_controllers:
            return
        elapsed = max(0.0, now - self.started_at)
        if not self._bot_observations or now - self._bot_observation_at >= BOT_OBSERVATION_SECONDS:
            observation = observe_arena(
                (self._observed_snake(snake, now) for snake in self.snakes.values() if snake.alive),
                (ObservedStar(pickup.id, pickup.x, pickup.y) for pickup in self.pickups.values() if pickup.kind == "star"),
                width=ARENA_WIDTH, height=ARENA_HEIGHT, elapsed=elapsed,
            )
            self._bot_observations.append((now, observation))
            self._bot_observation_at = now
        # Every controller sees the same prior frame, never another bot's new input.
        observed = next((frame for stamp, frame in reversed(self._bot_observations)
                         if stamp <= now - BOT_OBSERVATION_SECONDS), None)
        if observed is None:
            return
        for snake in self.snakes.values():
            if not snake.is_bot or not snake.alive or snake.cashout_deadline is not None:
                continue
            controller = self._bot_controllers.get(snake.id)
            if controller is None:
                continue
            decision = controller.decide(
                observed, self._observed_snake(snake, now), collected_micros=snake.round_score_micros,
                elapsed=elapsed, remaining=max(0.0, self.duration - elapsed),
                cashout_available=self._cashout_open(elapsed),
            )
            if math.isfinite(decision.angle):
                snake.angle = decision.angle % math.tau
            if decision.cashout_requested:
                try:
                    await self.request_cashout(snake.id, str(uuid.uuid5(uuid.NAMESPACE_URL, f"cashout:{snake.id}")))
                except HTTPException:
                    # A collision or round transition may have closed eligibility.
                    pass

    async def _simulate(self, dt: float, *, allow_body_collisions: bool = True) -> None:
        self._sync_hourly_coins()
        now = time.monotonic()
        await self._drive_bots(now)
        previous_heads = {snake.id: (snake.x, snake.y) for snake in self.snakes.values() if snake.alive}
        mixed = any(snake.is_bot for snake in self.snakes.values())
        for snake in self.snakes.values():
            if not snake.alive: continue
            speed = BOOST_SPEED if snake.speed_active_until > now else BASE_SPEED
            snake.x += math.cos(snake.angle) * speed * dt
            snake.y += math.sin(snake.angle) * speed * dt
            snake.body.append((snake.x, snake.y))
            if len(snake.body) > 42: snake.body.pop(0)
            if not mixed:
                self._collect_pickups(snake)
        if mixed:
            self._collect_contested_pickups(now)
        hits = find_head_collisions((
            SnakeCollider(snake.id, self._snake_size(snake), snake.body,
                          previous_heads[snake.id], (snake.x, snake.y))
            for snake in self.snakes.values() if snake.alive
        ), cell_size=CELL) if allow_body_collisions else {}
        deaths: list[tuple[SnakeState, SnakeState | None]] = []
        for snake in self.snakes.values():
            if not snake.alive:
                continue
            if (snake.x < WALL_MARGIN or snake.x > ARENA_WIDTH - WALL_MARGIN
                or snake.y < WALL_MARGIN or snake.y > ARENA_HEIGHT - WALL_MARGIN):
                deaths.append((snake, None))
                continue
            if not allow_body_collisions:
                continue
            hit = hits.get(snake.id)
            if hit:
                deaths.append((snake, self.snakes[hit]))
        # Purchases received while the tick settles should see its pending eliminations.
        self._pending_deaths = {victim.id for victim, _ in deaths}
        try:
            for victim, killer in deaths:
                await self._eliminate(victim, killer, reason="snake" if killer else "wall")
        finally:
            self._pending_deaths.clear()

    def _sync_hourly_coins(self) -> None:
        now = time.time()
        hour = int(now // 3600)
        if int(now % 3600) >= 30 or self.last_coin_hour == hour:
            return
        self.last_coin_hour = hour
        for index in range(30):
            pickup_id = f"coin-{hour}-{index}"
            self.pickups[pickup_id] = Pickup(
                id=pickup_id,
                kind="snk_coin",
                x=random.uniform(70, ARENA_WIDTH - 70),
                y=random.uniform(70, ARENA_HEIGHT - 70),
                value_micros=SNK_COIN_MICROS,
                expires_at=time.monotonic() + 30,
            )

    def _collect_pickups(self, snake: SnakeState) -> None:
        now = time.monotonic()
        for pickup_id, pickup in list(self.pickups.items()):
            if pickup.expires_at and pickup.expires_at <= now:
                self.pickups.pop(pickup_id, None)
                continue
            if snake.is_bot and pickup.kind != "star":
                continue
            distance = math.hypot(snake.x - pickup.x, snake.y - pickup.y)
            radius = 155 if pickup.kind == "star" and snake.magnet_active_until > now else 24
            if distance > radius:
                continue
            if pickup.kind == "star":
                snake.round_score_micros += pickup.value_micros
                if not self.cash_star_rewards:
                    snake.bonus_round_score_micros += pickup.bonus_value_micros
                snake.collected_stars += 1
            else:
                snake.collected_snk_coins += 1
            self.pickups.pop(pickup_id, None)

    def _collect_contested_pickups(self, now: float) -> None:
        """Award once from post-movement positions, independent of actor ordering."""
        grid: dict[tuple[int, int], list[SnakeState]] = {}
        maximum_radius = 24
        for snake in self.snakes.values():
            if snake.alive:
                grid.setdefault((math.floor(snake.x / CELL), math.floor(snake.y / CELL)), []).append(snake)
                if snake.magnet_active_until > now:
                    maximum_radius = 155
        for pickup_id, pickup in list(self.pickups.items()):
            if pickup.expires_at is not None and pickup.expires_at <= now:
                self.pickups.pop(pickup_id, None)
                continue
            reach = maximum_radius if pickup.kind == "star" else 24
            candidates = []
            for cell_x in range(math.floor((pickup.x - reach) / CELL), math.floor((pickup.x + reach) / CELL) + 1):
                for cell_y in range(math.floor((pickup.y - reach) / CELL), math.floor((pickup.y + reach) / CELL) + 1):
                    for snake in grid.get((cell_x, cell_y), ()):
                        if snake.is_bot and pickup.kind != "star":
                            continue
                        radius = 155 if pickup.kind == "star" and snake.magnet_active_until > now else 24
                        distance = (snake.x - pickup.x) ** 2 + (snake.y - pickup.y) ** 2
                        if distance <= radius ** 2:
                            candidates.append((distance, snake))
            if not candidates:
                continue
            nearest = min(distance for distance, _ in candidates)
            tied = [snake for distance, snake in candidates if math.isclose(distance, nearest, rel_tol=0, abs_tol=1e-9)]
            winner = tied[0] if len(tied) == 1 else min(
                tied, key=lambda snake: uuid.uuid5(uuid.NAMESPACE_URL, f"pickup:{pickup_id}:{snake.id}").int,
            )
            if pickup.kind == "star":
                winner.round_score_micros += pickup.value_micros
                if not self.cash_star_rewards:
                    winner.bonus_round_score_micros += pickup.bonus_value_micros
                winner.collected_stars += 1
            else:
                winner.collected_snk_coins += 1
            self.pickups.pop(pickup_id, None)

    async def _eliminate(self, victim: SnakeState, killer: SnakeState | None, *, reason: str) -> None:
        failed_cashout = None
        async with self._lock:
            if not victim.alive or self.state != "running":
                return
            victim.alive = False
            if not victim.is_bot:
                voice_manager.revoke(self.round_id, victim.id)
            victim.speed_active_until = 0.0
            victim.held_speed_request_id = None
            victim.death_reason = reason
            if victim.cashout_deadline is not None:
                victim.cashout_deadline = None
                victim.collected_snk_coins = 0
                failed_cashout = victim.cashout_event = {
                    "type": "cashout.failed", "request_id": victim.cashout_request_id,
                    "reason": reason, "round_score_micros": 0, "bonus_round_score_micros": 0,
                    "payout_micros": 0, "bonus_payout_micros": 0,
                }
            dropped_micros = victim.bounty_micros + victim.round_score_micros
            bonus_dropped_micros = (
                0 if self.cash_star_rewards else victim.bonus_bounty_micros + victim.bonus_round_score_micros
            )
            values = split_star_value(dropped_micros, STAR_COUNT)
            trail = victim.body[::max(1, len(victim.body) // STAR_COUNT)] or [(victim.x, victim.y)]
            distributed_value = distributed_bonus = 0
            # Cumulative integer quotas keep each star proportional and conserve the exact bonus total.
            for index, value in enumerate(values):
                distributed_value += value
                bonus_quota = distributed_value * bonus_dropped_micros // max(1, dropped_micros)
                x, y = trail[min(index, len(trail) - 1)]
                pickup_id = str(uuid.uuid4())
                self.pickups[pickup_id] = Pickup(
                    pickup_id, "star",
                    max(10, min(ARENA_WIDTH - 10, x + random.uniform(-12, 12))),
                    max(10, min(ARENA_HEIGHT - 10, y + random.uniform(-12, 12))),
                    value,
                    bonus_value_micros=bonus_quota - distributed_bonus,
                )
                distributed_bonus = bonus_quota
            victim.round_score_micros = 0
            victim.bonus_round_score_micros = 0
            if killer:
                killer.kills += 1
            await run_transaction(lambda db: record_star_drop(
                db, self.round_id, killer.id if killer else None, victim.id, dropped_micros,
                bonus_dropped_micros=bonus_dropped_micros,
            ))
        event = {
            "type": "elimination", "round_id": self.round_id, "reason": reason,
            "victim_id": victim.id, "victim_name": victim.name, "victim_is_bot": victim.is_bot,
            "killer_id": killer.id if killer else None, "killer_name": killer.name if killer else None,
            "killer_is_bot": killer.is_bot if killer else False,
            "dropped_stars": STAR_COUNT, "dropped_micros": dropped_micros,
            "bonus_dropped_micros": bonus_dropped_micros,
        }
        for websocket in self.websockets.values():
            self._queue_event(websocket, event)
        if failed_cashout and (websocket := self.websockets.get(victim.id)):
            self._queue_event(websocket, failed_cashout)

    def snapshot(self, elapsed: float) -> dict:
        now = time.monotonic()
        remaining = max(0, self.duration - int(elapsed))
        return {
            "type": "snapshot",
            "round_id": self.round_id, "mode": self.mode,
            "server_time": time.time(),
            "remaining": remaining, "remaining_seconds": remaining,
            "opening_grace_remaining_seconds": max(0, math.ceil(BODY_COLLISION_GRACE_SECONDS - elapsed)),
            "collection_remaining_seconds": (
                max(0, math.ceil(self.collection_deadline - now)) if self.collection_deadline is not None else None
            ),
            "collection_survivor_id": self.collection_survivor_id,
            "cashout_available": self._cashout_open(elapsed),
            "alive_players": self._remaining_players(),
            "human_players": sum(snake.alive and not snake.is_bot for snake in self.snakes.values()),
            "bot_players": sum(snake.alive and snake.is_bot for snake in self.snakes.values()),
            "snakes": [self._snake_snapshot(snake, now) for snake in self.snakes.values()],
            "pickups": [
                {"id": pickup.id, "kind": pickup.kind, "x": round(pickup.x, 2), "y": round(pickup.y, 2),
                 "value_micros": pickup.value_micros,
                 "bonus_value_micros": 0 if self.cash_star_rewards else pickup.bonus_value_micros,
                 "label": "SNK 0.03" if pickup.kind == "snk_coin" else None}
                for pickup in self.pickups.values()
            ],
        }

    @staticmethod
    def _snake_size(snake: SnakeState) -> float:
        return min(25.0, 19.0 + snake.collected_stars * .35)

    def _snake_snapshot(self, snake: SnakeState, now: float) -> dict:
        samples = snake.body[::2]
        if samples[-1:] != snake.body[-1:]:
            samples.append(snake.body[-1])
        return {
            "id": snake.id, "name": snake.name, "x": round(snake.x, 2), "y": round(snake.y, 2),
            "angle": round(snake.angle, 4), "body": [[round(x, 1), round(y, 1)] for x, y in samples],
            "last_input_sequence": 0 if snake.is_bot else snake.last_sequence,
            "speed": BOOST_SPEED if snake.speed_active_until > now else BASE_SPEED,
            "size": self._snake_size(snake), "segments": len(snake.body),
            "color": snake.color, "accent": snake.accent, "pattern": snake.pattern,
            "alive": snake.alive, "is_bot": snake.is_bot, "kills": snake.kills,
            "bounty_micros": snake.bounty_micros, "bonus_bounty_micros": snake.bonus_bounty_micros,
            "death_reason": snake.death_reason, "round_score_micros": snake.round_score_micros,
            "bonus_round_score_micros": snake.bonus_round_score_micros,
            "cashout_value_micros": snake.round_score_micros if snake.alive else 0,
            "loot_value_micros": snake.round_score_micros + snake.bounty_micros if snake.alive else 0,
            "cashout_remaining_seconds": (
                max(0, snake.cashout_deadline - now) if snake.cashout_deadline is not None else None
            ),
            "collected_stars": snake.collected_stars, "collected_snk_coins": snake.collected_snk_coins,
            "powers": {"magnet": snake.magnet_active_until > now,
                       "speed": snake.speed_active_until > now, "camera": snake.camera_active},
        }

    @staticmethod
    async def _write(websocket: WebSocket, event: dict | str) -> None:
        try:
            send = websocket.send_text(event) if isinstance(event, str) else websocket.send_json(event)
            await asyncio.wait_for(send, timeout=.35)
        except (RuntimeError, OSError, TimeoutError, WebSocketDisconnect):
            pass

    async def _wait_for_snapshot(self, websocket: WebSocket) -> None:
        if (pending := self._snapshot_sends.get(websocket)) and not pending.done():
            await asyncio.gather(pending, return_exceptions=True)

    async def _send(self, websocket: WebSocket, event: dict) -> None:
        if delivery := self._event_deliveries.get(websocket):
            # Direct messages, especially a terminal result, take priority over
            # a deferred picture of an earlier game state.
            delivery.latest_snapshot = None
            delivery.allow_snapshot = False
            await asyncio.gather(delivery.task, return_exceptions=True)
        await self._wait_for_snapshot(websocket)
        await self._write(websocket, event)

    def _queue_event(self, websocket: WebSocket, event: dict) -> None:
        # A round can enqueue at most one elimination per entrant and one personal
        # cash-out result per connection. Deliver them in order outside the tick.
        if delivery := self._event_deliveries.get(websocket):
            delivery.events.append(event)
            return
        events = deque([event])
        task = asyncio.create_task(self._deliver_events(websocket, events))
        self._event_deliveries[websocket] = EventDelivery(events, task)

    async def _deliver_events(self, websocket: WebSocket, events: deque[dict]) -> None:
        try:
            await self._wait_for_snapshot(websocket)
            while events:
                await self._write(websocket, events.popleft())
            delivery = self._event_deliveries.get(websocket)
            if delivery is not None:
                # Elimination events are queued inside the simulation tick.
                # Keep its newest snapshot instead of losing the entire 10 Hz
                # frame merely because the event task has not run yet.
                latest = delivery.latest_snapshot
                delivery.latest_snapshot = None
                delivery.allow_snapshot = False
                if latest is not None and self.state == "running":
                    await self._write(websocket, latest)
            # A critical event can arrive while that one snapshot is in flight.
            # Drain it in order, but never start an unbounded snapshot flush loop.
            while events:
                await self._write(websocket, events.popleft())
        finally:
            self._event_deliveries.pop(websocket, None)

    def _queue_snapshot(self, elapsed: float) -> None:
        # Send only the newest frame to sockets able to take it. Keep at most one
        # frame in flight per connection without making the simulator wait for it.
        ready, deferred = [], []
        for websocket in self.websockets.values():
            if delivery := self._event_deliveries.get(websocket):
                if delivery.allow_snapshot:
                    deferred.append(delivery)
            elif (pending := self._snapshot_sends.get(websocket)) is None or pending.done():
                ready.append(websocket)
        if not ready and not deferred:
            return
        encoded = json.dumps(self.snapshot(elapsed), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        for delivery in deferred:
            delivery.latest_snapshot = encoded
        for websocket in ready:
            self._snapshot_sends[websocket] = asyncio.create_task(self._write(websocket, encoded))

    async def _reject_entry(self, websocket: WebSocket, message: str) -> None:
        await self._send(websocket, {"type": "error", "code": "entry_rejected", "message": message})
        try:
            await asyncio.wait_for(websocket.close(code=4409), timeout=.35)
        except (RuntimeError, OSError, TimeoutError, WebSocketDisconnect):
            pass

    async def broadcast(self, event: dict, *, include_participant: bool = False) -> None:
        await asyncio.gather(*(
            self._send(websocket, {**event, "participant_id": pid} if include_participant else event)
            for pid, websocket in tuple(self.websockets.items())
        ))

    async def disconnect(self, participant_id: str) -> None:
        if await self.cancel(participant_id, notify=False):
            return
        async with self._lock:
            websocket = self.websockets.pop(participant_id, None)
            voice_manager.revoke(self.round_id, participant_id)
            if websocket:
                if pending := self._snapshot_sends.pop(websocket, None):
                    pending.cancel()
                if delivery := self._event_deliveries.pop(websocket, None):
                    delivery.task.cancel()
            snake = self.snakes.get(participant_id)
            if self.state != "running" or not snake or not snake.alive or participant_id in self.disconnect_tasks:
                return
            snake.speed_active_until = 0.0
            snake.held_speed_request_id = None
            self.disconnect_tasks[participant_id] = asyncio.create_task(self._expire_disconnect(participant_id))

    async def _expire_disconnect(self, participant_id: str) -> None:
        try:
            await asyncio.sleep(DISCONNECT_GRACE_SECONDS)
            if participant_id not in self.websockets and (snake := self.snakes.get(participant_id)):
                await self._eliminate(snake, None, reason="disconnect")
        except Exception:
            logger.exception("Could not settle disconnect in round %s", self.round_id)
        finally:
            self.disconnect_tasks.pop(participant_id, None)

    def standings(self) -> list[dict]:
        ranked = sorted(
            self.snakes.values(),
            key=lambda snake: (
                not snake.alive,
                not snake.cashed_out,
                -(snake.round_score_micros if snake.alive or snake.cashed_out else 0),
                -snake.kills,
                -len(snake.body),
                snake.id,
            ),
        )
        return [
            {"participant_id": snake.id, "name": snake.name, "rank": rank, "kills": snake.kills,
             "round_score_micros": snake.round_score_micros if snake.alive or snake.cashed_out else 0,
             "bonus_round_score_micros": snake.bonus_round_score_micros if snake.alive or snake.cashed_out else 0,
             "earnings_micros": snake.earnings_micros, "bonus_earnings_micros": snake.bonus_earnings_micros,
             "collected_stars": snake.collected_stars, "collected_snk_coins": snake.collected_snk_coins,
             "size": self._snake_size(snake), "segments": len(snake.body),
             "survived": snake.alive or snake.cashed_out, "cashed_out": snake.cashed_out,
             "is_winner": self.state == "complete" and snake.id == self.winner_id,
             "is_bot": snake.is_bot, "death_reason": snake.death_reason}
            for rank, snake in enumerate(ranked, start=1)
        ]

    async def finish(self, *, time_expired: bool = False) -> None:
        async with self._lock:
            if self.state != "running":
                return
            survivors = [snake.id for snake in self.snakes.values() if snake.alive]
            winner_id = survivors[0] if len(survivors) == 1 and not time_expired else None
            winner_is_bot = winner_id is not None and self.snakes[winner_id].is_bot
            paid_winner_id = winner_id if not winner_is_bot else None

            async def settle_with_summary(db: AsyncSession) -> tuple[int, dict[str, int]]:
                payout = await self._settle_round(db, paid_winner_id, time_expired=time_expired)
                return payout, await self._round_settlement_summary(db)

            # Build the displayed receipt from the same transaction that banks
            # the winner and settles the remaining pool. Publish only after commit.
            winner_payout, settlement = await run_transaction(settle_with_summary)
            if paid_winner_id:
                winner = self.snakes[paid_winner_id]
                winner.earnings_micros = winner_payout
                winner.bonus_earnings_micros = winner.bonus_round_score_micros
            if winner_id:
                end_reason = "last_survivor"
            elif not survivors:
                end_reason = "no_survivor"
            elif time_expired:
                end_reason = "time_limit"
            elif not any(not self.snakes[pid].is_bot for pid in survivors):
                end_reason = "no_human_survivor"
            else:
                end_reason = "time_limit"
            self.winner_id = winner_id
            self.state = "complete"
            voice_manager.close_room(self.round_id)
            for task in self.disconnect_tasks.values():
                task.cancel()
            self.disconnect_tasks.clear()

        rankings = self.standings()
        by_player = {result["participant_id"]: result for result in rankings}
        outcome = {"end_reason": end_reason, "winner_id": winner_id, "winner_is_bot": winner_is_bot, "settlement": settlement}
        await asyncio.gather(*(
            self._send(websocket, {
                "type": "round_complete", "round_id": self.round_id, "mode": self.mode,
                "top_three": rankings[:3], "player": by_player.get(pid), **outcome,
            })
            for pid, websocket in tuple(self.websockets.items())
            if (snake := self.snakes.get(pid)) is None or not snake.cashout_event
        ))
        await self.broadcast({"type": "round.end", "round_id": self.round_id, "leaderboard": rankings[:5], **outcome})

    async def _round_settlement_summary(self, db: AsyncSession) -> dict[str, int]:
        """Describe the settled star pool, including earlier completed cash-outs.

        Bot seats have no wallet payout. Their funded bounties, unclaimed stars
        and other unpaid bounty value are already included in the round-fund
        entry; they must not be presented as additional paid winnings.
        """
        paid, bonus_paid = (await db.execute(
            select(
                func.coalesce(func.sum(Participant.earnings_micros), 0),
                func.coalesce(func.sum(Participant.bonus_earnings_micros), 0),
            ).where(Participant.round_id == self.round_id, Participant.is_bot.is_(False))
        )).one()
        returned, bonus_returned = (await db.execute(
            select(
                func.coalesce(func.sum(LedgerEntry.amount_micros), 0),
                func.coalesce(func.sum(LedgerEntry.bonus_amount_micros), 0),
            ).where(
                LedgerEntry.round_id == self.round_id,
                LedgerEntry.kind == "round_fund",
                LedgerEntry.idempotency_key == f"round-fund:{self.round_id}",
                LedgerEntry.user_id.is_(None),
            )
        )).one()
        return {
            "bounty_pool_micros": int(paid + returned),
            "bonus_bounty_pool_micros": int(bonus_paid + bonus_returned),
            "player_payouts_micros": int(paid),
            "bonus_player_payouts_micros": int(bonus_paid),
            "returned_to_fund_micros": int(returned),
            "bonus_returned_to_fund_micros": int(bonus_returned),
        }

    async def _settle_round(self, db: AsyncSession, winner_id: str | None, *, time_expired: bool = False) -> int:
        row = await db.get(Round, self.round_id, with_for_update=True)
        if not row or row.state != "running":
            raise RuntimeError(f"Round {self.round_id} is not available for settlement")
        remaining = sorted(
            (snake for snake in self.snakes.values() if not snake.cashed_out),
            key=lambda snake: (snake.user_id or "", snake.id),
        )
        winner_payout = 0
        for snake in remaining:
            if snake.is_bot:
                if snake.alive:
                    await settle_bot_outcome(
                        db, snake.id, state="timed_out" if time_expired else "survived",
                        stars=snake.collected_stars, kills=snake.kills,
                    )
                else:
                    participant = await db.get(Participant, snake.id)
                    participant.kills = snake.kills
                    participant.collected_stars = snake.collected_stars
                continue
            if snake.alive:
                winner = snake.id == winner_id
                payout = await settle_round_survivor(
                    db, snake.id, snake.round_score_micros if winner else 0,
                    snake.collected_stars, snake.collected_snk_coins, snake.kills, payout=winner,
                    bonus_round_score_micros=snake.bonus_round_score_micros if winner else 0,
                )
                if winner:
                    winner_payout = payout
            else:
                await bank_round_progress(db, snake.id, 0, snake.collected_stars, snake.collected_snk_coins)
                participant = await db.get(Participant, snake.id)
                participant.kills = snake.kills
        await settle_round_fund(db, self.round_id)
        row.state = "complete"
        row.ended_at = datetime.now(timezone.utc)
        return winner_payout


class GameHub:
    def __init__(self):
        self.waiting: dict[int, GameRoom] = {}
        self.memberships: dict[str, tuple[GameRoom, str]] = {}
        self._lock = asyncio.Lock()

    async def join(self, websocket: WebSocket, user_id: str, tier_cents: int) -> tuple[GameRoom, QueuedPlayer]:
        policy = await self._check_eligibility(user_id, tier_cents)
        async with self._lock:
            self.memberships = {
                member: (room, pid) for member, (room, pid) in self.memberships.items()
                if (room.state in {"waiting", "starting"} and pid in room.queued)
                or (room.state == "running" and pid in room.snakes and room.snakes[pid].alive)
            }
            if user_id in self.memberships:
                raise HTTPException(409, "أنت في قائمة انتظار أو جولة بالفعل")
            entrant = QueuedPlayer(id=str(uuid.uuid4()), user_id=user_id)
            room = self.waiting.get(tier_cents)
            if not room or not await room.enqueue(websocket, entrant):
                room = GameRoom(
                    str(uuid.uuid4()), tier_cents, policy.minimum, cash_star_rewards=True,
                    bot_fill_enabled=policy.bot_fill_enabled,
                )
                self.waiting[tier_cents] = room
                await room.enqueue(websocket, entrant)
            self.memberships[user_id] = (room, entrant.id)
            return room, entrant

    @staticmethod
    async def _check_eligibility(user_id: str, tier_cents: int) -> MatchmakingPolicy:
        async with SessionLocal() as db:
            tier = await db.get(Tier, tier_cents)
            if not tier or not tier.enabled:
                raise HTTPException(404, "الفئة غير متاحة")
            user = await db.get(User, user_id)
            if not user:
                raise HTTPException(401, "الحساب غير متاح")
            if tier_cents > 1 and not user.has_funded:
                raise HTTPException(403, "أودع $10 أولاً لفتح هذه الفئة")
            wallet = await db.get(Wallet, user_id)
            split = EntrySplit.for_tier(tier_cents)
            if not wallet:
                raise HTTPException(404, "المحفظة غير موجودة")
            play_balance = wallet.balance_micros + wallet.bonus_balance_micros
            if not getattr(wallet, f"tickets_{tier_cents}", 0) and play_balance < split.platform_micros + split.bounty_micros:
                raise HTTPException(409, "الرصيد غير كافٍ")
            configured = await db.get(AppSetting, "core")
            values = configured.value if configured else None
            return MatchmakingPolicy(configured_min_round_players(values), configured_bot_fill(values) and tier_cents == 1)


hub = GameHub()
