"""Admin host, browser origin and session audience boundaries."""

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session as DatabaseSession

from app import admin_access, config, main, security
from app.database import Base, get_db
from app.models import Session, User, Wallet

ADMIN = "https://admin.example.test"
GAME = "https://game.example.test"
PASSWORD = "acceptance-only-password"


@pytest.fixture(scope="module")
def password_hash():
    return security.hash_password(PASSWORD)


@pytest.fixture
def isolated_admin_app(monkeypatch, password_hash):
    monkeypatch.setenv("ADMIN_ORIGIN", ADMIN)
    monkeypatch.setenv("FRONTEND_ORIGIN", GAME)
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")
    monkeypatch.setenv("LIVE_PAYMENTS_ENABLED", "false")
    monkeypatch.setenv("AUTO_WITHDRAWALS_ENABLED", "false")
    config.get_settings.cache_clear()
    configured = config.get_settings()
    monkeypatch.setattr(main, "settings", configured)
    monkeypatch.setattr(admin_access, "get_settings", lambda: configured)
    monkeypatch.setattr(security, "get_settings", lambda: configured)
    main.auth_attempts.clear()

    async def forbid_provider_http(*args, **kwargs):
        raise AssertionError("Admin host tests must never contact an external service")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbid_provider_http)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    original_overrides = main.app.dependency_overrides.copy()
    with DatabaseSession(engine, expire_on_commit=False) as database:
        db = AsyncMock(spec=AsyncSession, wraps=database)

        async def test_database():
            yield db

        main.app.dependency_overrides[get_db] = test_database
        expires = datetime.now(timezone.utc) + timedelta(hours=1)
        database.add_all([
            User(id="ops", email="ops@example.com", display_name="Operator", role="admin",
                 password_hash=password_hash, referral_code="OPS"),
            User(id="player", email="player@example.com", display_name="Player", role="player",
                 password_hash=password_hash, referral_code="PLAYER"),
            Wallet(user_id="ops", balance_micros=0),
            Wallet(user_id="player", balance_micros=1_000_000),
            Session(user_id="ops", token_hash=security.session_hash("old-game-admin"), expires_at=expires),
            Session(user_id="player", token_hash=security.session_hash("game-player"), expires_at=expires),
            Session(user_id="ops", token_hash=security.session_hash("admin-token", admin=True), expires_at=expires),
            Session(user_id="player", token_hash=security.session_hash("bound-player", admin=True), expires_at=expires),
        ])
        database.commit()
        try:
            yield SimpleNamespace(app=main.app, database=database, db=db, settings=configured)
        finally:
            main.app.dependency_overrides.clear()
            main.app.dependency_overrides.update(original_overrides)
            main.auth_attempts.clear()
            config.get_settings.cache_clear()
    engine.dispose()


def admin_cookie(token="admin-token"):
    return {"Cookie": f"{security.ADMIN_COOKIE_NAME}={token}"}


def game_cookie(token="game-player"):
    return {"Cookie": f"{security.COOKIE_NAME}={token}"}


async def test_admin_login_creates_secure_host_cookie_with_separate_session_audience(isolated_admin_app):
    app = isolated_admin_app.app
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ADMIN) as client:
        login = await client.post("/api/admin-auth/login", headers={"Origin": ADMIN},
                                  json={"identifier": "ops@example.com", "password": PASSWORD})
        assert login.status_code == 200 and login.json()["role"] == "admin"
        assert login.headers["Cache-Control"] == "no-store"
        cookie = login.headers["Set-Cookie"]
        assert cookie.startswith(security.ADMIN_COOKIE_NAME + "=")
        assert all(flag in cookie for flag in ("Secure", "HttpOnly", "Path=/", "SameSite=strict"))
        assert "Domain=" not in cookie
        token = login.cookies[security.ADMIN_COOKIE_NAME]
        assert isolated_admin_app.database.get(Session, security.session_hash(token, admin=True)) is not None
        assert isolated_admin_app.database.get(Session, security.session_hash(token)) is None
        profile = await client.get("/api/admin-auth/me")
        assert profile.status_code == 200 and profile.json()["id"] == "ops"
        assert profile.headers["Cache-Control"] == "no-store"
        assert (await client.get("/api/admin/users")).status_code == 200


@pytest.mark.parametrize("identity,password", [
    ("player@example.com", PASSWORD), ("ops@example.com", "incorrect-password"),
    ("missing@example.com", PASSWORD),
])
async def test_non_admin_or_invalid_login_never_creates_a_session(isolated_admin_app, identity, password):
    before = isolated_admin_app.database.scalar(select(func.count()).select_from(Session))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=isolated_admin_app.app), base_url=ADMIN) as client:
        result = await client.post("/api/admin-auth/login", headers={"Origin": ADMIN},
                                   json={"identifier": identity, "password": password})
    assert result.status_code == 401
    assert "Set-Cookie" not in result.headers
    assert password not in result.text
    assert isolated_admin_app.database.scalar(select(func.count()).select_from(Session)) == before


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/admin/users"), ("GET", "/api/admin/transactions"),
    ("GET", "/api/admin-auth/me"), ("POST", "/api/admin-auth/login"),
    ("POST", "/api/admin-auth/logout"), ("PATCH", "/api/admin/config/matchmaking"),
])
async def test_admin_routes_are_unavailable_on_game_host_even_with_admin_credentials(
    isolated_admin_app, method, path,
):
    headers = {**admin_cookie(), "Origin": GAME, "X-Forwarded-Host": "admin.example.test"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=isolated_admin_app.app), base_url=GAME) as client:
        result = await client.request(method, path, headers=headers,
                                      json={"identifier": "ops@example.com", "password": PASSWORD})
    assert result.status_code == 404
    assert result.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("headers", [
    {}, game_cookie("old-game-admin"), admin_cookie("old-game-admin"), game_cookie("admin-token"),
])
async def test_game_admin_session_cannot_be_replayed_as_admin_host_session(isolated_admin_app, headers):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=isolated_admin_app.app), base_url=ADMIN) as client:
        result = await client.get("/api/admin-auth/me", headers=headers)
    assert result.status_code == 401
    assert "ops@example.com" not in result.text


async def test_valid_admin_scoped_session_still_requires_admin_role(isolated_admin_app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=isolated_admin_app.app), base_url=ADMIN) as client:
        result = await client.get("/api/admin/users", headers=admin_cookie("bound-player"))
    assert result.status_code == 403


@pytest.mark.parametrize("origin", [GAME, "https://untrusted.example.test", "null"])
@pytest.mark.parametrize("method,path", [
    ("GET", "/api/admin-auth/me"), ("POST", "/api/admin-auth/logout"),
    ("PATCH", "/api/admin/config/matchmaking"), ("OPTIONS", "/api/admin/users"),
])
async def test_admin_origin_boundary_covers_reads_writes_and_preflight(isolated_admin_app, origin, method, path):
    headers = {**admin_cookie(), "Origin": origin, "Access-Control-Request-Method": "GET"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=isolated_admin_app.app), base_url=ADMIN) as client:
        result = await client.request(method, path, headers=headers, json={"min_round_players": 5})
    assert result.status_code == 403
    assert result.headers["Cache-Control"] == "no-store"
    assert isolated_admin_app.database.get(Session, security.session_hash("admin-token", admin=True)) is not None


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/me"), ("GET", "/api/wallet"), ("GET", "/api/status"),
    ("POST", "/api/auth/login"), ("POST", "/api/auth/register"),
    ("POST", "/api/deposits/coinpayments/ipn"),
    ("POST", "/api/deposits/coinpayments/webhook"),
    ("POST", "/api/withdrawals/coinpayments/ipn"),
    ("GET", "/api/voice/config"), ("POST", "/api/voice/token"),
    ("POST", "/api/voice/webhook"),
])
async def test_game_and_payment_routes_are_unavailable_on_admin_host(isolated_admin_app, method, path):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=isolated_admin_app.app), base_url=ADMIN) as client:
        result = await client.request(method, path, headers={**admin_cookie(), "Origin": ADMIN}, json={})
    assert result.status_code == 404


@pytest.mark.parametrize("headers", [admin_cookie(), game_cookie("admin-token")])
async def test_admin_session_cannot_authenticate_to_game_player_api(isolated_admin_app, headers):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=isolated_admin_app.app), base_url=GAME) as client:
        result = await client.get("/api/me", headers=headers)
    assert result.status_code == 401


async def test_existing_game_sessions_login_and_wallet_continue_working(isolated_admin_app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=isolated_admin_app.app), base_url=GAME) as client:
        assert (await client.get("/api/me", headers=game_cookie())).json()["id"] == "player"
        wallet = await client.get("/api/wallet", headers=game_cookie())
        assert wallet.status_code == 200 and wallet.json()["wallet"]["balance_micros"] == 1_000_000
        assert (await client.get("/api/me", headers=game_cookie("old-game-admin"))).json()["role"] == "admin"
        login = await client.post("/api/auth/login", headers={"Origin": GAME},
                                  json={"identifier": "player@example.com", "password": PASSWORD})
        assert login.status_code == 200
        assert security.COOKIE_NAME in login.cookies and security.ADMIN_COOKIE_NAME not in login.cookies
        assert (await client.get("/api/me")).json()["id"] == "player"


async def test_admin_logout_deletes_only_admin_session_and_expires_secure_cookie(isolated_admin_app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=isolated_admin_app.app), base_url=ADMIN) as client:
        response = await client.post("/api/admin-auth/logout", headers={**admin_cookie(), "Origin": ADMIN})
        assert response.status_code == 204
        assert all(flag in response.headers["Set-Cookie"] for flag in (security.ADMIN_COOKIE_NAME, "Secure", "HttpOnly", "Max-Age=0"))
        assert (await client.get("/api/admin-auth/me", headers=admin_cookie())).status_code == 401
    assert isolated_admin_app.database.get(Session, security.session_hash("admin-token", admin=True)) is None
    assert isolated_admin_app.database.get(Session, security.session_hash("old-game-admin")) is not None


@pytest.mark.parametrize("origin", [
    "http://admin.example.test", "https://admin.example.test:8443", "https://user:pass@admin.example.test",
    "https://admin.example.test/admin", "https://admin.example.test?query=1", "https://admin.example.test/#fragment",
    "https://", "//admin.example.test", "https://admin.example.test:invalid",
    "https://admin.example.test ", "https://[::1]",
])
def test_invalid_admin_origin_configuration_is_rejected(origin):
    with pytest.raises(ValidationError):
        config.Settings(_env_file=None, admin_origin=origin)


def test_admin_origin_configuration_is_canonicalized():
    configured = config.Settings(_env_file=None, admin_origin="https://ADMIN.Example.Test:443/")
    assert configured.admin_origin == ADMIN


@pytest.mark.parametrize("token,expected_id", [("admin-token", None), ("game-player", "player")])
async def test_game_websocket_authentication_preserves_session_audience(isolated_admin_app, monkeypatch, token, expected_id):
    @asynccontextmanager
    async def session_factory():
        yield isolated_admin_app.db

    monkeypatch.setattr(security, "SessionLocal", session_factory)
    websocket = SimpleNamespace(cookies={security.COOKIE_NAME: token})
    user = await security.websocket_user(websocket)
    assert (user.id if user else None) == expected_id


async def test_voice_moderation_uses_admin_host_and_voice_controls_keep_origin_protection(isolated_admin_app, monkeypatch):
    from app import voice
    configured = config.Settings(_env_file=None, voice_enabled=True, livekit_url="wss://voice.example.test",
                                 livekit_api_url="http://internal.test", livekit_api_key="fixture-key",
                                 livekit_api_secret="fixture-voice-secret-at-least-thirty-two-characters")
    monkeypatch.setattr(voice, "get_settings", lambda: configured)
    transport = httpx.ASGITransport(app=isolated_admin_app.app)
    async with httpx.AsyncClient(transport=transport, base_url=GAME) as game_client:
        assert (await game_client.get("/api/admin/voice/reports", headers=game_cookie())).status_code == 404
        denied = await game_client.post("/api/voice/token", headers={**game_cookie(), "Origin": "https://untrusted.example.test"}, json={})
        assert denied.status_code == 403
        # A foreign Origin does not replace the required provider signature.
        invalid_hook = await game_client.post("/api/voice/webhook", headers={"Origin": "https://untrusted.example.test", "Authorization": "invalid"}, content="{}")
        assert invalid_hook.status_code == 401
    async with httpx.AsyncClient(transport=transport, base_url=ADMIN) as admin_client:
        assert (await admin_client.get("/api/admin/voice/reports", headers=admin_cookie("bound-player"))).status_code == 403
        assert (await admin_client.get("/api/admin/voice/reports", headers=admin_cookie())).status_code == 200
