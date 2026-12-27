"""Voice authorization and transport isolation; no microphone, media or live provider."""
import asyncio
import base64
import hashlib
import json
import math
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import NAMESPACE_URL, uuid4, uuid5

import httpx
import jwt
import pytest
from fastapi import FastAPI
from livekit import api
from pydantic import ValidationError
from sqlalchemy import create_engine, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session as DatabaseSession

from app import game, security, voice
from app.config import Settings
from app.database import Base, get_db
from app.models import AuditEvent, Session, User, VoiceBan, VoiceReport, Wallet


def identifier(label):
    return str(uuid5(NAMESPACE_URL, "snickz-voice-tests:" + label))


U1, U2, OPS = (identifier(label) for label in ("one", "two", "ops"))
P1, P2, RID = (identifier(label) for label in ("seat-one", "seat-two", "round"))
KEY = "voice-test-key"
SECRET = "voice-test-secret-with-at-least-thirty-two-characters"
BINDING = {"round_id": RID, "participant_id": P1}


class Socket:
    def __init__(self):
        self.messages = []

    async def send_json(self, message):
        self.messages.append(message)

    async def send_text(self, message):
        self.messages.append(json.loads(message))


@pytest.fixture
async def setup(monkeypatch):
    settings = Settings(_env_file=None, voice_enabled=True, livekit_url="wss://voice.example.test",
                        livekit_api_url="http://127.0.0.1:7880", livekit_api_key=KEY, livekit_api_secret=SECRET)
    monkeypatch.setattr(voice, "get_settings", lambda: settings)
    monkeypatch.setattr(game, "get_settings", lambda: settings)
    monkeypatch.setattr(security, "get_settings", lambda: settings)
    manager = voice.VoiceManager()
    monkeypatch.setattr(voice, "manager", manager)
    monkeypatch.setattr(game, "voice_manager", manager)
    voice.attempts.clear()
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with DatabaseSession(engine, expire_on_commit=False) as database:
        db = AsyncMock(spec=AsyncSession, wraps=database)
        expires = datetime.now(timezone.utc) + timedelta(hours=1)
        database.add_all([
            User(id=U1, display_name="One", password_hash="never-return-hash", referral_code="ONE", snk_id="SNK-ONE", email="private-one@example.test"),
            User(id=U2, display_name="Two", password_hash="never-return-hash", referral_code="TWO", snk_id="SNK-TWO"),
            User(id=OPS, display_name="Operator", role="admin", password_hash="never-return-hash", referral_code="OPS"),
            Wallet(user_id=U1, balance_micros=123_456), Wallet(user_id=U2, balance_micros=654_321),
            Session(user_id=U1, token_hash=security.hash_token("one-token"), expires_at=expires),
            Session(user_id=U2, token_hash=security.hash_token("two-token"), expires_at=expires),
            Session(user_id=OPS, token_hash=security.hash_token("ops-token"), expires_at=expires),
        ])
        database.commit()
        app = FastAPI()
        app.include_router(voice.router)

        async def test_database():
            return db

        @asynccontextmanager
        async def sessions():
            yield db

        app.dependency_overrides[get_db] = test_database
        monkeypatch.setattr(voice, "SessionLocal", sessions)
        room = game.GameRoom(RID, 1, minimum=5, bot_fill_enabled=True)
        room.queued = {P1: game.QueuedPlayer(P1, U1), P2: game.QueuedPlayer(P2, U2)}
        room.websockets = {P1: Socket(), P2: Socket()}
        monkeypatch.setattr(game.hub, "memberships", {U1: (room, P1), U2: (room, P2)})
        service = SimpleNamespace(
            create_room=AsyncMock(), remove_participant=AsyncMock(), delete_room=AsyncMock(),
            list_rooms=AsyncMock(return_value=SimpleNamespace(rooms=[])),
            list_participants=AsyncMock(return_value=SimpleNamespace(participants=[])),
        )

        @asynccontextmanager
        async def provider():
            yield SimpleNamespace(room=service)

        monkeypatch.setattr(voice, "provider", provider)
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
        try:
            yield SimpleNamespace(settings=settings, manager=manager, database=database, db=db, app=app,
                                  client=client, room=room, service=service)
        finally:
            await manager.shutdown()
            await client.aclose()
            voice.attempts.clear()
    engine.dispose()


def sign_in(setup, who="one"):
    setup.client.cookies.set(security.COOKIE_NAME, who + "-token")


async def test_voice_routes_require_real_accounts_and_admin_privileges(setup):
    assert (await setup.client.get("/api/voice/config")).status_code == 401
    assert (await setup.client.post("/api/voice/token", json=BINDING)).status_code == 401
    assert (await setup.client.get("/api/admin/voice/reports")).status_code == 401
    sign_in(setup)
    for path in ("status", "reports", "bans"):
        assert (await setup.client.get("/api/admin/voice/" + path)).status_code == 403
    setup.service.create_room.assert_not_awaited()


async def test_waiting_room_token_is_short_lived_microphone_only_and_bound_to_authoritative_seat(setup):
    sign_in(setup)
    result = await setup.client.post("/api/voice/token", json=BINDING)
    assert result.status_code == 200
    assert result.headers["Cache-Control"] == "no-store"
    data = result.json()
    assert data["round_id"] == RID and data["participant_id"] == P1
    assert data["room_name"] == voice.ROOM_PREFIX + RID and data["expires_in_seconds"] == 30
    assert data["url"] == "wss://voice.example.test"
    assert SECRET not in result.text
    claims = jwt.decode(data["token"], SECRET, algorithms=["HS256"], issuer=KEY)
    assert claims["sub"] == P1 and claims["name"] == "One"
    assert claims["exp"] - claims["nbf"] == 30
    assert claims["video"] == {
        "roomCreate": False, "roomList": False, "roomRecord": False, "roomAdmin": False,
        "roomJoin": True, "room": voice.room_name(RID), "canPublish": True, "canSubscribe": True,
        "canPublishData": False, "canPublishSources": ["microphone"], "canUpdateOwnMetadata": False,
    }
    request = setup.service.create_room.await_args.args[0]
    assert request.max_participants == 30 and request.name == voice.room_name(RID)
    assert setup.manager.admissions[(RID, P1)].user_id == U1


@pytest.mark.parametrize("replacement", [{"round_id": identifier("wrong")}, {"participant_id": P2}])
async def test_token_cannot_join_another_room_or_impersonate_another_seat(setup, replacement):
    sign_in(setup)
    assert (await setup.client.post("/api/voice/token", json={**BINDING, **replacement})).status_code == 403
    setup.service.create_room.assert_not_awaited()


@pytest.mark.parametrize("case", ["dead", "cashed_out", "bot", "disconnected", "wrong_user", "complete", "pending_death"])
async def test_ineligible_participants_cannot_obtain_voice_access(setup, case):
    sign_in(setup)
    room = setup.room
    room.state = "running"
    snake = room._new_snake(P1, "One", U1)
    room.snakes = {P1: snake}
    if case == "dead": snake.alive = False
    if case == "cashed_out": snake.cashed_out = True
    if case == "bot": snake.is_bot = True
    if case == "disconnected": room.websockets.pop(P1)
    if case == "wrong_user": snake.user_id = U2
    if case == "complete": room.state = "complete"
    if case == "pending_death": room._pending_deaths.add(P1)
    assert (await setup.client.post("/api/voice/token", json=BINDING)).status_code == 403
    setup.service.create_room.assert_not_awaited()


async def test_provider_outage_never_changes_queue_or_wallets(setup):
    sign_in(setup)
    setup.service.create_room.side_effect = TimeoutError
    response = await setup.client.post("/api/voice/token", json=BINDING)
    assert response.status_code == 503
    assert setup.room.state == "waiting" and set(setup.room.queued) == {P1, P2}
    assert setup.database.get(Wallet, U1).balance_micros == 123_456
    assert not setup.manager.admissions


@pytest.mark.parametrize("race", ["departure", "ban"])
async def test_membership_and_bans_are_rechecked_after_provider_await(setup, race):
    sign_in(setup)

    async def racing_provider(_):
        if race == "departure":
            setup.room.websockets.pop(P1)
        else:
            setup.database.add(VoiceBan(user_id=U1, banned=True, reason="moderation"))
            setup.database.commit()
    setup.service.create_room.side_effect = racing_provider
    assert (await setup.client.post("/api/voice/token", json=BINDING)).status_code == 403
    assert not setup.manager.admissions


async def test_disabled_voice_and_banned_users_are_reported_without_minting_tokens(setup):
    sign_in(setup)
    setup.settings.voice_enabled = False
    assert (await setup.client.get("/api/voice/config")).json()["enabled"] is False
    assert (await setup.client.post("/api/voice/token", json=BINDING)).status_code == 503
    setup.settings.voice_enabled = True
    setup.database.add(VoiceBan(user_id=U1, banned=True, reason="moderation"))
    setup.database.commit()
    assert (await setup.client.get("/api/voice/config")).json()["enabled"] is False
    assert (await setup.client.post("/api/voice/token", json=BINDING)).status_code == 403
    setup.service.create_room.assert_not_awaited()


async def test_leaving_voice_cannot_evict_someone_else_and_forgets_consent_immediately(setup):
    setup.manager.admit(U1, RID, P1)
    setup.manager.admit(U2, RID, P2)
    sign_in(setup)
    assert (await setup.client.post("/api/voice/leave", json={**BINDING, "participant_id": P2})).status_code == 403
    assert (await setup.client.post("/api/voice/leave", json=BINDING)).status_code == 204
    assert (RID, P1) not in setup.manager.admissions and (RID, P2) in setup.manager.admissions
    await asyncio.gather(*setup.manager.tasks.values())
    request = setup.service.remove_participant.await_args.args[0]
    assert request.identity == P1 and request.room == voice.room_name(RID)
    assert request.revoke_token_ts > 0


async def test_waiting_room_reports_are_metadata_only_and_deduplicated(setup):
    sign_in(setup)
    body = {"round_id": RID, "target_participant_id": P2, "reason": "abuse", "details": "Unwanted language"}
    first = await setup.client.post("/api/voice/reports", json=body)
    second = await setup.client.post("/api/voice/reports", json=body)
    assert first.status_code == second.status_code == 200 and first.json() == second.json()
    assert setup.database.scalar(select(func.count(VoiceReport.id))) == 1
    record = setup.database.get(VoiceReport, first.json()["id"])
    assert (record.reporter_id, record.target_id, record.round_id, record.status) == (U1, U2, RID, "open")
    assert not any("audio" in column.name for column in VoiceReport.__table__.columns)
    assert (await setup.client.post("/api/voice/reports", json={**body, "target_participant_id": P1})).status_code == 422
    assert (await setup.client.post("/api/voice/reports", json={**body, "round_id": identifier("elsewhere")})).status_code == 403
    assert (await setup.client.post("/api/voice/reports", json={**body, "details": "x" * 501})).status_code == 422


async def test_admin_resolves_reports_and_controls_voice_bans_with_audited_idempotent_changes(setup):
    sign_in(setup)
    reported = (await setup.client.post("/api/voice/reports", json={"round_id": RID, "target_participant_id": P2, "reason": "spam"})).json()
    sign_in(setup, "ops")
    listing = await setup.client.get("/api/admin/voice/reports?status=open")
    assert listing.json()["total"] == 1
    row = listing.json()["reports"][0]
    assert row["target_id"] == U2 and row["target_snk_id"] == "SNK-TWO" and row["reporter_name"] == "One"
    assert "private-one@example.test" not in listing.text and "never-return-hash" not in listing.text
    for _ in range(2):
        assert (await setup.client.post(f"/api/admin/voice/reports/{reported['id']}/resolve")).json()["status"] == "resolved"
    assert setup.database.scalar(select(func.count(AuditEvent.id)).where(AuditEvent.action == "voice_report_resolved")) == 1
    setup.manager.admit(U2, RID, P2)
    for _ in range(2):
        banned = await setup.client.put(f"/api/admin/voice/bans/{U2}", json={"banned": True, "reason": "Repeated abuse"})
        assert banned.status_code == 200 and banned.json()["banned"] is True
    assert (RID, P2) not in setup.manager.admissions
    assert setup.database.scalar(select(func.count(AuditEvent.id)).where(AuditEvent.action == "voice_ban_updated")) == 1
    listing = (await setup.client.get("/api/admin/voice/bans")).json()
    assert listing["total"] == 1 and listing["bans"][0]["user_id"] == U2
    assert (await setup.client.put(f"/api/admin/voice/bans/{U2}", json={"banned": False, "reason": "Reviewed"})).json()["banned"] is False
    assert (await setup.client.get("/api/admin/voice/bans")).json()["total"] == 0
    assert setup.database.get(Wallet, U2).balance_micros == 654_321


def webhook_body(participant=P1, *, room=None, event_id=None):
    body = json.dumps({"event": "participant_joined", "id": event_id or str(uuid4()), "createdAt": int(time.time()),
                       "room": {"name": room or voice.room_name(RID)}, "participant": {"identity": participant}})
    digest = base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
    token = api.AccessToken(KEY, SECRET).with_sha256(digest).with_ttl(timedelta(seconds=30)).to_jwt()
    return body, token


async def test_webhooks_require_valid_signature_and_body_hash(setup):
    body, token = webhook_body()
    assert (await setup.client.post("/api/voice/webhook", content=body)).status_code == 401
    assert (await setup.client.post("/api/voice/webhook", content=body + " ", headers={"Authorization": token})).status_code == 401
    assert (await setup.client.post("/api/voice/webhook", content="x" * 65_537, headers={"Authorization": token})).status_code == 413
    assert not setup.manager.tasks and not setup.manager.seen_webhooks


async def test_signed_join_webhook_evicts_departed_token_replay_and_deduplicates_callbacks(setup):
    setup.manager.admit(U1, RID, P1)
    body, token = webhook_body()
    assert (await setup.client.post("/api/voice/webhook", content=body, headers={"Authorization": token})).status_code == 204
    setup.service.remove_participant.assert_not_awaited()
    setup.room.websockets.pop(P1)
    body, token = webhook_body()
    for _ in range(2):
        assert (await setup.client.post("/api/voice/webhook", content=body, headers={"Authorization": token})).status_code == 204
    await asyncio.gather(*setup.manager.tasks.values())
    setup.service.remove_participant.assert_awaited_once()
    assert (RID, P1) not in setup.manager.admissions
    body, token = webhook_body(room="qa-voice-isolated")
    await setup.client.post("/api/voice/webhook", content=body, headers={"Authorization": token})
    assert setup.service.remove_participant.await_count == 1


async def test_periodic_reconciliation_catches_lost_webhooks_bans_and_unknown_managed_peers(setup):
    setup.manager.admit(U1, RID, P1)
    setup.manager.admit(U2, RID, P2)
    setup.database.add(VoiceBan(user_id=U2, banned=True, reason="moderation"))
    setup.database.commit()
    setup.service.list_rooms.return_value = SimpleNamespace(rooms=[SimpleNamespace(name=voice.room_name(RID)), SimpleNamespace(name="qa-voice-isolated")])
    unknown = identifier("unknown-seat")
    setup.service.list_participants.return_value = SimpleNamespace(participants=[SimpleNamespace(identity=pid) for pid in (P1, P2, unknown)])
    await setup.manager.reconcile()
    await asyncio.gather(*setup.manager.tasks.values())
    removed = {call.args[0].identity for call in setup.service.remove_participant.await_args_list}
    assert removed == {P2, unknown}
    assert setup.service.list_participants.await_count == 1
    assert (RID, P1) in setup.manager.admissions and (RID, P2) not in setup.manager.admissions


async def test_voice_departure_does_not_wait_for_provider_or_freeze_surviving_player_input(setup, monkeypatch):
    room = setup.room
    room.state = "running"
    room.snakes = {pid: room._new_snake(pid, pid, uid) for pid, uid in ((P1, U1), (P2, U2))}
    setup.manager.admit(U1, RID, P1)
    blocked = asyncio.Event()
    async def stalled_provider(_):
        await blocked.wait()
    setup.service.remove_participant.side_effect = stalled_provider

    async def no_money(callback):
        return None
    monkeypatch.setattr(game, "run_transaction", no_money)
    await asyncio.wait_for(room._eliminate(room.snakes[P1], room.snakes[P2], reason="snake"), .2)
    assert not room.snakes[P1].alive and (RID, P1) not in setup.manager.admissions
    room.input(P2, math.pi / 2, 1)
    assert room.snakes[P2].angle == math.pi / 2
    assert setup.manager.tasks
    blocked.set()


async def test_cancellation_and_completed_cashout_revoke_voice_without_waiting_for_audio(setup, monkeypatch):
    setup.manager.admit(U1, RID, P1)
    await setup.room.cancel(P1, notify=False)
    assert (RID, P1) not in setup.manager.admissions
    room = setup.room
    room.state = "running"
    human = room._new_snake(P2, "Two", U2)
    human.round_score_micros = 625
    human.cashout_deadline = 100
    human.cashout_request_id = str(uuid4())
    room.snakes = {P2: human}
    setup.manager.admit(U2, RID, P2)

    async def cashout(callback):
        return SimpleNamespace(earnings_micros=625, bonus_payout_micros=0, payout_micros=625,
                               balance_micros=654_946, bonus_balance_micros=0, permanent_score_micros=625)
    monkeypatch.setattr(game, "run_transaction", cashout)
    await asyncio.wait_for(room._complete_cashouts(101), .2)
    assert human.cashed_out and (RID, P2) not in setup.manager.admissions


async def test_revocation_work_is_bounded_and_shutdown_cancels_pending_audio_operations(setup):
    async def never(_):
        await asyncio.Event().wait()
    setup.service.remove_participant.side_effect = never
    for index in range(voice.MAX_REVOCATIONS + 20):
        pid = identifier(str(index))
        setup.manager.admit(U1, RID, pid)
        setup.manager.revoke(RID, pid)
    assert len(setup.manager.tasks) == voice.MAX_REVOCATIONS
    assert not setup.manager.admissions
    await asyncio.wait_for(setup.manager.shutdown(), 1)
    assert not setup.manager.tasks and not setup.manager.worker_task


async def test_disabling_admission_still_cleans_existing_sfu_sessions_and_starts_cleanup_worker(setup):
    setup.manager.admit(U1, RID, P1)
    setup.settings.voice_enabled = False
    assert not setup.manager.authorized(RID, P1, set())
    setup.service.list_rooms.return_value = SimpleNamespace(rooms=[SimpleNamespace(name=voice.room_name(RID))])
    setup.service.list_participants.return_value = SimpleNamespace(participants=[SimpleNamespace(identity=P1)])
    await setup.manager.reconcile()
    await asyncio.gather(*setup.manager.tasks.values())
    assert not setup.manager.admissions
    assert setup.service.remove_participant.await_count >= 1
    setup.manager.start()
    assert setup.manager.worker_task is not None
    await setup.manager.shutdown()


async def test_reconciliation_failure_in_one_room_cannot_starve_other_rooms(setup, monkeypatch):
    other_round = identifier("second-round")
    rooms = [SimpleNamespace(name=voice.room_name(rid)) for rid in (RID, other_round)]
    setup.service.list_rooms.return_value = SimpleNamespace(rooms=rooms)
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(voice, "time", SimpleNamespace(monotonic=lambda: clock.now, time=time.time))

    async def stalled_first_room(request):
        if request.room == voice.room_name(RID):
            clock.now += 3
            raise TimeoutError
        return SimpleNamespace(participants=[SimpleNamespace(identity=P2)])
    setup.service.list_participants.side_effect = stalled_first_room
    await setup.manager.reconcile()
    assert setup.service.list_participants.await_count == 1
    await setup.manager.reconcile()
    await asyncio.gather(*setup.manager.tasks.values())
    calls = setup.service.list_participants.await_args_list
    assert calls[1].args[0].room == voice.room_name(other_round)
    assert any(call.args[0].room == voice.room_name(other_round) for call in setup.service.remove_participant.await_args_list)


def test_voice_configuration_fails_closed_and_keeps_secrets_out_of_validation_errors():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, voice_enabled=True)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, voice_enabled=True, livekit_url="ws://voice.example.test", livekit_api_url="http://internal",
                 livekit_api_key=KEY, livekit_api_secret=SECRET, session_cookie_secure=True)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, voice_turn_url="turns:turn.example.test:5349")
