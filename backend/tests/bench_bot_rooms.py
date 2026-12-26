"""Local GameRoom load probe, without sockets, accounts, or a database.

Run from backend with PYTHONPATH=. python tests/bench_bot_rooms.py --bots 29.
The benchmark supplies 30 ASGI WebSocket clients. Unoccupied human connections
observe the room so a 29-bot run still exercises 30 snapshot streams.
"""

import argparse
import asyncio
import json
import math
import random
import time
from collections import Counter
from contextlib import suppress
from dataclasses import dataclass, field
from statistics import median, quantiles
from unittest.mock import patch

import httpx
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from app import game
from app.bots import BotController
from app.config import Settings


SEATS = 30
STEP = .05
API_INTERVAL = .015


@dataclass
class SocketProbe:
    incoming: asyncio.Queue = field(default_factory=asyncio.Queue)
    outgoing: asyncio.Queue = field(default_factory=asyncio.Queue)
    received: Counter = field(default_factory=Counter)
    snapshot_delivery_ms: list[float] = field(default_factory=list)
    snapshot_gap_ms: list[float] = field(default_factory=list)
    last_snapshot: float | None = None

    async def consume(self):
        while True:
            frame = await self.outgoing.get()
            if frame["type"] == "websocket.close":
                return
            payload = json.loads(frame["text"])
            self.received[payload["type"]] += 1
            if payload["type"] == "snapshot":
                now = time.time()
                self.snapshot_delivery_ms.append((now - payload["server_time"]) * 1000)
                if self.last_snapshot is not None:
                    self.snapshot_gap_ms.append((now - self.last_snapshot) * 1000)
                self.last_snapshot = now


def describe(samples: list[float]) -> dict[str, float | int]:
    if len(samples) < 2:
        return {"samples": len(samples)}
    points = quantiles(samples, n=100)
    return {
        "samples": len(samples), "p50_ms": round(median(samples), 3),
        "p95_ms": round(points[94], 3), "p99_ms": round(points[98], 3), "max_ms": round(max(samples), 3),
    }


def create_room(bot_count: int) -> game.GameRoom:
    room = game.GameRoom("benchmark-room", 1, minimum=SEATS, bot_fill_enabled=True)
    room.state = "running"
    room.mode = "demo"
    for seat in range(SEATS):
        pid = f"seat-{seat:02}"
        is_bot = seat < bot_count
        snake = room._new_snake(pid, pid, None if is_bot else f"test-user-{seat:02}")
        snake.is_bot = is_bot
        room.snakes[pid] = snake
        if is_bot:
            room._bot_controllers[pid] = BotController(pid)
    for index in range(32):
        pid = f"test-star-{index}"
        x = game.ARENA_WIDTH / 2 + (index % 8 - 3.5) * 55
        y = game.ARENA_HEIGHT / 2 + (index // 8 - 1.5) * 55
        room.pickups[pid] = game.Pickup(pid, "star", x, y, 1000)
    return room


def create_app(room: game.GameRoom) -> FastAPI:
    app = FastAPI()

    @app.get("/health")
    async def health():
        return {"status": "ok", "round_state": room.state}

    @app.websocket("/bench/{client_id}")
    async def websocket(peer: WebSocket, client_id: str):
        await peer.accept()
        room.websockets[client_id] = peer
        try:
            while True:
                event = await peer.receive_json()
                if event["type"] == "input":
                    room.input(client_id, event["angle"], event["sequence"])
        except WebSocketDisconnect:
            pass
        finally:
            room.websockets.pop(client_id, None)

    return app


async def start_socket(app: FastAPI, client_id: str, probe: SocketProbe) -> asyncio.Task:
    scope = {
        "type": "websocket", "asgi": {"version": "3.0", "spec_version": "2.4"},
        "path": f"/bench/{client_id}", "root_path": "", "headers": [],
        "query_string": b"", "subprotocols": [], "scheme": "ws", "client": ("127.0.0.1", 0),
        "server": ("benchmark.invalid", 80),
    }
    await probe.incoming.put({"type": "websocket.connect"})
    task = asyncio.create_task(app(scope, probe.incoming.get, probe.outgoing.put))
    accepted = await asyncio.wait_for(probe.outgoing.get(), 2)
    assert accepted["type"] == "websocket.accept"
    return task


async def probe_api(app: FastAPI, stop: asyncio.Event) -> tuple[list[float], list[float]]:
    loop = asyncio.get_running_loop()
    scheduled = loop.time()
    handler_ms, scheduled_ms = [], []
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://benchmark.invalid") as client:
        while not stop.is_set():
            started = loop.time()
            response = await client.get("/health")
            finished = loop.time()
            response.raise_for_status()
            handler_ms.append((finished - started) * 1000)
            scheduled_ms.append((finished - scheduled) * 1000)
            # Skip missed dispatch slots so a backlog does not falsify subsequent latency.
            scheduled = max(scheduled + API_INTERVAL, finished)
            await asyncio.sleep(max(0, scheduled - loop.time()))
    return handler_ms, scheduled_ms


async def run(bot_count: int, seconds: float, fake_db_ms: float) -> dict:
    random.seed(720)
    with patch.object(game, "get_settings", return_value=Settings(round_capacity=SEATS)):
        room = create_room(bot_count)
    app = create_app(room)
    probes = {pid: SocketProbe() for pid in room.snakes}
    calls = Counter()

    async def transaction(callback):
        if fake_db_ms > 0:
            await asyncio.sleep(fake_db_ms / 1000)
        return await callback(None)

    async def record_drop(*_, **__):
        calls["eliminations"] += 1

    async def settle_bot(*_, **__):
        calls["bot_outcomes"] += 1

    with (
        patch.object(game, "run_transaction", transaction),
        patch.object(game, "record_star_drop", record_drop),
        patch.object(game, "settle_bot_outcome", settle_bot),
    ):
        routes = await asyncio.gather(*(start_socket(app, pid, probe) for pid, probe in probes.items()))
        readers = [asyncio.create_task(probe.consume()) for probe in probes.values()]
        stop = asyncio.Event()
        api = asyncio.create_task(probe_api(app, stop))
        loop = asyncio.get_running_loop()
        room.started_at = time.monotonic() - game.BODY_COLLISION_GRACE_SECONDS
        deadline = loop.time()
        tick_ms, late_ms = [], []
        min_bots = bot_count
        try:
            for tick in range(round(seconds / STEP)):
                await asyncio.sleep(max(0, deadline - loop.time()))
                started = loop.time()
                late_ms.append(max(0, started - deadline) * 1000)
                for pid, snake in room.snakes.items():
                    if snake.is_bot or not snake.alive:
                        continue
                    # Repeatable moving humans push toward the action and use the real input gate.
                    goal_x = game.ARENA_WIDTH / 2 + 105 * math.cos(tick / 25)
                    goal_y = game.ARENA_HEIGHT / 2 + 105 * math.sin(tick / 25)
                    angle = math.atan2(goal_y - snake.y, goal_x - snake.x)
                    await probes[pid].incoming.put({
                        "type": "websocket.receive",
                        "text": json.dumps({"type": "input", "angle": angle, "sequence": tick + 1}),
                    })
                now = time.monotonic()
                await room._simulate(STEP)
                await room._complete_cashouts(now)
                if tick % 2 == 0:
                    room._queue_snapshot(now - room.started_at)
                tick_ms.append((loop.time() - started) * 1000)
                min_bots = min(min_bots, sum(snake.alive and snake.is_bot for snake in room.snakes.values()))
                deadline += STEP
            await asyncio.gather(*room._snapshot_sends.values(),
                                 *(delivery.task for delivery in room._event_deliveries.values()))
        finally:
            stop.set()
            api_ms, api_scheduled_ms = await api
            for probe in probes.values():
                await probe.incoming.put({"type": "websocket.disconnect", "code": 1000})
            await asyncio.gather(*routes)
            for reader in readers:
                reader.cancel()
                with suppress(asyncio.CancelledError):
                    await reader
    snapshot_counts = [probe.received["snapshot"] for probe in probes.values()]
    assert min(snapshot_counts) > 0
    return {
        "initial_bots": bot_count, "minimum_alive_bots": min_bots, "websocket_clients": len(readers),
        "controlling_clients": SEATS - bot_count, "fake_db_ms": fake_db_ms,
        "ticks_above_50ms": sum(duration > 50 for duration in tick_ms), "tick_compute": describe(tick_ms),
        "tick_dispatch_delay": describe(late_ms), "api_handler": describe(api_ms),
        "api_with_dispatch_delay": describe(api_scheduled_ms),
        "snapshots_per_client": {"min": min(snapshot_counts), "max": max(snapshot_counts)},
        "snapshot_delivery": describe([latency for probe in probes.values() for latency in probe.snapshot_delivery_ms]),
        "snapshot_gap": describe([gap for probe in probes.values() for gap in probe.snapshot_gap_ms]),
        "fake_persistence_calls": dict(calls),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bots", type=int, default=29, choices=range(1, SEATS))
    parser.add_argument("--seconds", type=float, default=8)
    parser.add_argument("--fake-db-ms", type=float, default=.5)
    args = parser.parse_args()
    if not 1 <= args.seconds <= 60 or args.fake_db_ms < 0:
        parser.error("Use a duration of 1–60 seconds and a nonnegative fake database delay.")
    print(json.dumps(asyncio.run(run(args.bots, args.seconds, args.fake_db_ms)), indent=2))
