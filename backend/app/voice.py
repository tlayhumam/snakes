"""Opt-in, match-scoped voice. Media never traverses the simulation socket.

Only consent/membership and moderation metadata live here. LiveKit forwards
audio; no recording or transcription service is configured by the game.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import logging
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

import aiohttp
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from livekit import api
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from .config import get_settings
from .database import SessionLocal, get_db
from .models import AuditEvent, Participant, User, VoiceBan, VoiceReport
from .security import admin_user, current_user


router = APIRouter()
logger = logging.getLogger(__name__)
ROOM_PREFIX = "snickz-"
TOKEN_SECONDS = 30
CONTROL_TIMEOUT = 3
MAX_REVOCATIONS = 256
RECONCILE_SECONDS = 3


def configured() -> bool:
    settings = get_settings()
    return bool(settings.livekit_url and settings.livekit_api_url and settings.livekit_api_key and settings.livekit_api_secret)


def enabled() -> bool:
    return get_settings().voice_enabled and configured()


def room_name(round_id: str) -> str:
    return ROOM_PREFIX + str(UUID(round_id))


def managed_round(name: str) -> str | None:
    if not name.startswith(ROOM_PREFIX):
        return None
    try:
        identity = str(UUID(name[len(ROOM_PREFIX):]))
    except ValueError:
        return None
    return identity if name == ROOM_PREFIX + identity else None


def current_membership(user_id: str, round_id: str, participant_id: str):
    # Import lazily: game lifecycle hooks depend on the manager below.
    from .game import hub
    binding = hub.memberships.get(user_id)
    if binding is None:
        raise HTTPException(403, "الصوت متاح للمشاركين في الجولة الحالية فقط")
    room, pid = binding
    if room.round_id != round_id or pid != participant_id or pid not in room.websockets:
        raise HTTPException(403, "غرفة الصوت لا تطابق جولتك الحالية")
    if room.state in {"waiting", "starting"}:
        player = room.queued.get(pid)
        if player is not None and player.user_id == user_id:
            return room
    elif room.state == "running":
        snake = room.snakes.get(pid)
        if (snake is not None and snake.user_id == user_id and not snake.is_bot and snake.alive
            and not snake.cashed_out and pid not in room._pending_deaths):
            return room
    raise HTTPException(403, "غادرت قناة الصوت بعد خروجك من الجولة")


@asynccontextmanager
async def provider():
    settings = get_settings()
    client = api.LiveKitAPI(
        settings.livekit_api_url, settings.livekit_api_key, settings.livekit_api_secret.get_secret_value(),
        timeout=aiohttp.ClientTimeout(total=CONTROL_TIMEOUT), failover=False,
    )
    try:
        yield client
    finally:
        await client.aclose()


@dataclass(frozen=True)
class Admission:
    user_id: str
    round_id: str
    participant_id: str


class VoiceManager:
    """Bounded control work; lifecycle calls only enqueue, never await media IO."""

    def __init__(self):
        self.admissions: dict[tuple[str, str], Admission] = {}
        self.tasks: dict[tuple[str, str], asyncio.Task] = {}
        self.worker_task: asyncio.Task | None = None
        self.semaphore = asyncio.Semaphore(4)
        self.seen_webhooks: dict[str, float] = {}
        self._room_cursor = 0

    def admit(self, user_id: str, round_id: str, participant_id: str) -> None:
        self.admissions[(round_id, participant_id)] = Admission(user_id, round_id, participant_id)

    def _enqueue(self, key: tuple[str, str], work) -> None:
        if key in self.tasks or len(self.tasks) >= MAX_REVOCATIONS:
            return
        task = asyncio.create_task(self._run_control(key, work))
        self.tasks[key] = task

    async def _run_control(self, key, work) -> None:
        try:
            async with self.semaphore:
                async with asyncio.timeout(CONTROL_TIMEOUT + 1):
                    await work()
        except asyncio.CancelledError:
            raise
        except Exception:
            # No exception bodies: providers can include request URLs or tokens.
            logger.warning("Voice departure could not be confirmed; reconciliation will retry")
        finally:
            self.tasks.pop(key, None)

    async def remove(self, round_id: str, participant_id: str) -> None:
        async with provider() as client:
            try:
                await client.room.remove_participant(api.RoomParticipantIdentity(
                    room=room_name(round_id), identity=participant_id, revoke_token_ts=int(time.time()),
                ))
            except api.TwirpError as error:
                if error.code != api.TwirpErrorCode.NOT_FOUND:
                    raise

    def revoke(self, round_id: str, participant_id: str) -> None:
        key = (round_id, participant_id)
        if self.admissions.pop(key, None) is None or not configured():
            return
        self._enqueue(key, lambda: self.remove(round_id, participant_id))

    def revoke_user(self, user_id: str) -> None:
        for admission in tuple(self.admissions.values()):
            if admission.user_id == user_id:
                self.revoke(admission.round_id, admission.participant_id)

    def close_room(self, round_id: str) -> None:
        found = [key for key in self.admissions if key[0] == round_id]
        for key in found:
            self.admissions.pop(key, None)
        if not found or not configured():
            return

        async def close():
            async with provider() as client:
                try:
                    await client.room.delete_room(api.DeleteRoomRequest(room=room_name(round_id)))
                except api.TwirpError as error:
                    if error.code != api.TwirpErrorCode.NOT_FOUND:
                        raise
        self._enqueue((round_id, "*"), close)

    async def active_bans(self) -> set[str]:
        async with asyncio.timeout(CONTROL_TIMEOUT):
            async with SessionLocal() as db:
                return set((await db.scalars(select(VoiceBan.user_id).where(VoiceBan.banned.is_(True)))).all())

    def authorized(self, round_id: str, participant_id: str, bans: set[str] | None) -> bool:
        admission = self.admissions.get((round_id, participant_id))
        if not enabled() or admission is None or bans is None or admission.user_id in bans:
            return False
        try:
            current_membership(admission.user_id, round_id, participant_id)
        except HTTPException:
            return False
        return True

    async def reconcile(self) -> None:
        # A self-hosted JWT expiry does not disconnect an already joined peer.
        # Provider membership is checked even after a process restart or a lost webhook.
        bans = set()
        if enabled():
            try:
                bans = await self.active_bans()
            except Exception:
                bans = None  # Fail closed for voice; game simulation is independent.
        for key, admission in tuple(self.admissions.items()):
            if not self.authorized(*key, bans):
                self.revoke(admission.round_id, admission.participant_id)
        async with provider() as client:
            listed = await client.room.list_rooms(api.ListRoomsRequest())
            rooms = [room for room in listed.rooms if managed_round(room.name) is not None]
            if not rooms:
                return
            # Bound a pass, rotating its start so many active rooms cannot starve the rest.
            start = self._room_cursor % len(rooms)
            chosen = (rooms + rooms)[start:start + min(32, len(rooms))]
            deadline = time.monotonic() + 2
            for offset, room in enumerate(chosen):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                # Advance even when this particular room fails, so a failed
                # first room cannot starve the rest on every reconciliation pass.
                self._room_cursor = start + offset + 1
                round_id = managed_round(room.name)
                try:
                    async with asyncio.timeout(remaining):
                        participants = await client.room.list_participants(api.ListParticipantsRequest(room=room.name))
                except Exception:
                    continue
                for participant in participants.participants:
                    if not self.authorized(round_id, participant.identity, bans):
                        self.admissions.pop((round_id, participant.identity), None)
                        self._enqueue((round_id, participant.identity),
                                      lambda rid=round_id, pid=participant.identity: self.remove(rid, pid))

    async def _worker(self) -> None:
        while True:
            try:
                await self.reconcile()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("Voice reconciliation unavailable; gameplay continues independently")
            await asyncio.sleep(RECONCILE_SECONDS)

    def start(self) -> None:
        # A deployment can disable voice while an SFU still holds old sessions.
        # Continue cleanup whenever credentials exist, even with admission off.
        if configured() and self.worker_task is None:
            self.worker_task = asyncio.create_task(self._worker())

    async def shutdown(self) -> None:
        pending = [*self.tasks.values(), *([self.worker_task] if self.worker_task else [])]
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        self.tasks.clear()
        self.admissions.clear()
        self.seen_webhooks.clear()
        self.worker_task = None


manager = VoiceManager()
attempts: dict[tuple[str, str], deque[float]] = defaultdict(deque)


def rate_limit(user_id: str, operation: str, maximum: int) -> None:
    now = time.monotonic()
    for key in tuple(attempts):
        bucket = attempts[key]
        while bucket and now - bucket[0] >= 60:
            bucket.popleft()
        if not bucket:
            attempts.pop(key, None)
    bucket = attempts[(user_id, operation)]
    if len(bucket) >= maximum:
        raise HTTPException(429, "طلبات صوت كثيرة؛ حاول بعد قليل")
    bucket.append(now)


class VoiceBinding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    round_id: UUID
    participant_id: UUID


class ReportInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    round_id: UUID
    target_participant_id: UUID
    reason: Literal["abuse", "spam", "harassment", "other"]
    details: str = Field(default="", max_length=500)


class BanInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    banned: bool
    reason: str = Field(min_length=1, max_length=200)


async def require_voice(db: AsyncSession, user_id: str) -> None:
    if not enabled():
        raise HTTPException(503, "المحادثة الصوتية غير متاحة حالياً")
    ban = await db.get(VoiceBan, user_id)
    if ban and ban.banned:
        raise HTTPException(403, "تم إيقاف صلاحية المحادثة الصوتية لهذا الحساب")


@router.get("/api/voice/config")
async def voice_config(response: Response, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    if not enabled():
        return {"enabled": False, "reason": "المحادثة الصوتية غير متاحة حالياً"}
    ban = await db.get(VoiceBan, user.id)
    return {"enabled": not bool(ban and ban.banned), **({"reason": "تم إيقاف صلاحية الصوت لهذا الحساب"} if ban and ban.banned else {})}


@router.post("/api/voice/token")
async def voice_token(payload: VoiceBinding, response: Response, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    await require_voice(db, user.id)
    rid, pid = str(payload.round_id), str(payload.participant_id)
    current_membership(user.id, rid, pid)
    rate_limit(user.id, "join", 12)
    try:
        async with provider() as client:
            await client.room.create_room(api.CreateRoomRequest(
                name=room_name(rid), max_participants=30, empty_timeout=30, departure_timeout=10,
            ))
    except Exception:
        raise HTTPException(503, "تعذّر الاتصال بالصوت؛ يمكنك متابعة اللعب") from None
    current_membership(user.id, rid, pid)
    # Re-read after the provider await: bans and exits can race a token request.
    ban = await db.get(VoiceBan, user.id, populate_existing=True, with_for_update=True)
    if ban and ban.banned:
        raise HTTPException(403, "تم إيقاف صلاحية المحادثة الصوتية لهذا الحساب")
    current_membership(user.id, rid, pid)
    settings = get_settings()
    token = (api.AccessToken(settings.livekit_api_key, settings.livekit_api_secret.get_secret_value())
             .with_identity(pid).with_name(user.display_name).with_ttl(timedelta(seconds=TOKEN_SECONDS))
             .with_grants(api.VideoGrants(
                 room_join=True, room=room_name(rid), can_publish=True, can_subscribe=True,
                 can_publish_data=False, can_publish_sources=["microphone"], can_update_own_metadata=False,
                 room_create=False, room_admin=False, room_list=False, room_record=False,
             )).to_jwt())
    manager.admit(user.id, rid, pid)
    result = {"url": settings.livekit_url, "token": token, "room_name": room_name(rid), "round_id": rid,
              "participant_id": pid, "expires_in_seconds": TOKEN_SECONDS}
    if settings.voice_turn_url and settings.voice_turn_secret:
        username = f"{int(time.time()) + 900}:{pid}"
        credential = base64.b64encode(hmac.new(
            settings.voice_turn_secret.get_secret_value().encode(), username.encode(), hashlib.sha1,
        ).digest()).decode()
        result["ice_servers"] = [{"urls": [settings.voice_turn_url], "username": username, "credential": credential}]
    return result


@router.post("/api/voice/leave", status_code=204)
async def voice_leave(payload: VoiceBinding, user: User = Depends(current_user)):
    rid, pid = str(payload.round_id), str(payload.participant_id)
    admission = manager.admissions.get((rid, pid))
    if admission is not None and admission.user_id != user.id:
        raise HTTPException(403, "غرفة الصوت لا تطابق حسابك")
    if admission is not None:
        manager.revoke(rid, pid)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


async def report_target(db: AsyncSession, reporter: str, rid: str, target_pid: str) -> str:
    from .game import hub
    binding = hub.memberships.get(reporter)
    if binding is not None and binding[0].round_id == rid:
        room, _ = binding
        target = room.queued.get(target_pid) or room.snakes.get(target_pid)
        if target is not None and target.user_id and not getattr(target, "is_bot", False):
            return target.user_id
    target = await db.get(Participant, target_pid)
    own = await db.scalar(select(Participant.id).where(Participant.round_id == rid, Participant.user_id == reporter, Participant.is_bot.is_(False)))
    if own and target is not None and target.round_id == rid and target.user_id and not target.is_bot:
        return target.user_id
    raise HTTPException(403, "يمكنك الإبلاغ عن مشارك حقيقي في جولتك فقط")


@router.post("/api/voice/reports")
async def create_report(payload: ReportInput, response: Response, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    rid, pid = str(payload.round_id), str(payload.target_participant_id)
    target_id = await report_target(db, user.id, rid, pid)
    if target_id == user.id:
        raise HTTPException(422, "لا يمكنك الإبلاغ عن حسابك")
    existing = await db.scalar(select(VoiceReport).where(
        VoiceReport.round_id == rid, VoiceReport.reporter_id == user.id, VoiceReport.target_id == target_id,
    ))
    if existing is not None:
        return {"id": existing.id, "status": existing.status}
    rate_limit(user.id, "report", 6)
    report = VoiceReport(round_id=rid, reporter_id=user.id, target_id=target_id, target_participant_id=pid,
                         reason=payload.reason, details=payload.details.strip())
    db.add(report)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        report = await db.scalar(select(VoiceReport).where(
            VoiceReport.round_id == rid, VoiceReport.reporter_id == user.id, VoiceReport.target_id == target_id,
        ))
        if report is None:
            raise
    return {"id": report.id, "status": report.status}


@router.post("/api/voice/webhook", status_code=204)
async def voice_webhook(request: Request):
    if not configured():
        raise HTTPException(503, "voice unavailable")
    settings = get_settings()
    authorization = request.headers.get("authorization", "")
    if not authorization or len(authorization) > 4096:
        raise HTTPException(401, "invalid webhook")
    if authorization.startswith("Bearer "):
        authorization = authorization[7:]
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > 65_536:
            raise HTTPException(413, "webhook too large")
        chunks.append(chunk)
    body = b"".join(chunks)
    try:
        event = api.WebhookReceiver(api.TokenVerifier(
            settings.livekit_api_key, settings.livekit_api_secret.get_secret_value(), leeway=timedelta(seconds=5),
        )).receive(body.decode("utf-8"), authorization)
    except Exception:
        raise HTTPException(401, "invalid webhook") from None
    now = time.time()
    if not event.id or len(event.id) > 128 or abs(now - event.created_at) > 180:
        return Response(status_code=204)
    for identifier, expiry in tuple(manager.seen_webhooks.items()):
        if expiry < now:
            manager.seen_webhooks.pop(identifier, None)
    if event.id in manager.seen_webhooks:
        return Response(status_code=204)
    if len(manager.seen_webhooks) >= 2048:
        manager.seen_webhooks.pop(next(iter(manager.seen_webhooks)))
    manager.seen_webhooks[event.id] = now + 300
    rid = managed_round(event.room.name)
    if event.event == "participant_joined" and rid is not None:
        try:
            bans = await manager.active_bans()
        except Exception:
            bans = None
        if not manager.authorized(rid, event.participant.identity, bans):
            manager.admissions.pop((rid, event.participant.identity), None)
            manager._enqueue((rid, event.participant.identity), lambda: manager.remove(rid, event.participant.identity))
    return Response(status_code=204)


def utc(value: datetime | None):
    return value.replace(tzinfo=timezone.utc).isoformat() if value is not None else None


@router.get("/api/admin/voice/status")
async def admin_voice_status(response: Response, _: User = Depends(admin_user)):
    response.headers["Cache-Control"] = "no-store"
    available = False
    if enabled():
        try:
            async with provider() as client:
                await client.room.list_rooms(api.ListRoomsRequest())
            available = True
        except Exception:
            pass
    return {"enabled": get_settings().voice_enabled, "configured": configured(), "available": available}


@router.get("/api/admin/voice/reports")
async def admin_reports(
    response: Response, status: Literal["open", "resolved"] | None = None,
    offset: int = Query(default=0, ge=0, le=100_000), limit: int = Query(default=20, ge=1, le=100),
    _: User = Depends(admin_user), db: AsyncSession = Depends(get_db),
):
    response.headers["Cache-Control"] = "no-store"
    reporter, target = aliased(User), aliased(User)
    condition = VoiceReport.status == status if status else True
    total = await db.scalar(select(func.count(VoiceReport.id)).where(condition))
    rows = (await db.execute(select(VoiceReport, reporter, target)
                            .join(reporter, reporter.id == VoiceReport.reporter_id)
                            .join(target, target.id == VoiceReport.target_id).where(condition)
                            .order_by(VoiceReport.created_at.desc(), VoiceReport.id).offset(offset).limit(limit))).all()
    return {"total": total, "reports": [{
        "id": report.id, "round_id": report.round_id,
        "reporter_id": report.reporter_id, "reporter_name": by.display_name, "reporter_snk_id": by.snk_id,
        "target_id": report.target_id, "target_name": against.display_name, "target_snk_id": against.snk_id,
        "reason": report.reason, "details": report.details, "status": report.status,
        "created_at": utc(report.created_at), "resolved_at": utc(report.resolved_at),
    } for report, by, against in rows]}


@router.post("/api/admin/voice/reports/{report_id}/resolve")
async def resolve_report(report_id: UUID, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    report = await db.get(VoiceReport, str(report_id), with_for_update=True)
    if report is None:
        raise HTTPException(404, "البلاغ غير موجود")
    if report.status != "resolved":
        report.status = "resolved"
        report.resolved_at = datetime.now(timezone.utc)
        report.resolved_by = admin.id
        db.add(AuditEvent(actor_user_id=admin.id, action="voice_report_resolved", target_type="voice_report", target_id=report.id))
        await db.commit()
    return {"id": report.id, "status": report.status}


@router.get("/api/admin/voice/bans")
async def admin_bans(
    response: Response, offset: int = Query(default=0, ge=0, le=100_000), limit: int = Query(default=20, ge=1, le=100),
    _: User = Depends(admin_user), db: AsyncSession = Depends(get_db),
):
    response.headers["Cache-Control"] = "no-store"
    total = await db.scalar(select(func.count(VoiceBan.user_id)).where(VoiceBan.banned.is_(True)))
    rows = (await db.execute(select(VoiceBan, User).join(User, User.id == VoiceBan.user_id)
                            .where(VoiceBan.banned.is_(True)).order_by(VoiceBan.updated_at.desc(), VoiceBan.user_id)
                            .offset(offset).limit(limit))).all()
    return {"total": total, "bans": [{"user_id": ban.user_id, "display_name": user.display_name,
                                     "snk_id": user.snk_id, "reason": ban.reason, "updated_at": utc(ban.updated_at)}
                                    for ban, user in rows]}


@router.put("/api/admin/voice/bans/{user_id}")
async def set_ban(user_id: UUID, payload: BanInput, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    identity = str(user_id)
    if await db.get(User, identity) is None:
        raise HTTPException(404, "المستخدم غير موجود")
    reason = payload.reason.strip()
    if not reason:
        raise HTTPException(422, "سبب القرار مطلوب")
    ban = await db.get(VoiceBan, identity, with_for_update=True)
    if ban is None:
        ban = VoiceBan(user_id=identity, banned=False)
        db.add(ban)
    if ban.banned != payload.banned or ban.reason != reason:
        ban.banned, ban.reason, ban.updated_by = payload.banned, reason, admin.id
        ban.updated_at = datetime.now(timezone.utc)
        db.add(AuditEvent(actor_user_id=admin.id, action="voice_ban_updated", target_type="user", target_id=identity,
                          details={"banned": payload.banned, "reason": reason}))
        await db.commit()
    if payload.banned:
        manager.revoke_user(identity)
    return {"user_id": identity, "banned": payload.banned, "reason": reason}
