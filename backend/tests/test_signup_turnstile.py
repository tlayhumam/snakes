"""Verify signup bot protection before account creation and referral rewards."""

import asyncio
from collections import OrderedDict
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session as DatabaseSession

from app import config, main, security, turnstile
from app.database import Base, get_db
from app.models import ReferralReward, Session, User, Wallet

FRONTEND_ORIGIN = "https://game.example.com"
SITE_KEY = "fixture-site-key"
SECRET_KEY = "fixture-secret-key"
PAYLOAD = {
    "email": "new-player@example.com", "display_name": "New player", "password": "player-password",
    "referral_code": "REFERRER", "turnstile_token": "fixture-challenge",
}
VALID_CHALLENGE = {"success": True, "hostname": "game.example.com", "action": "signup"}


def settings_for_signup(*, enabled=True):
    return config.Settings(_env_file=None, frontend_origin=FRONTEND_ORIGIN,
                           turnstile_site_key=SITE_KEY if enabled else None,
                           turnstile_secret_key=SECRET_KEY if enabled else None)


@pytest.fixture(scope="module")
def referrer_password_hash():
    return security.hash_password("referrer-password")


@pytest.fixture
def signup_app(monkeypatch, referrer_password_hash):
    monkeypatch.setattr(main, "settings", settings_for_signup())
    monkeypatch.setattr(turnstile, "_accepted_tokens", OrderedDict())
    monkeypatch.setattr(turnstile, "_inflight_tokens", set())
    main.auth_attempts.clear()
    provider = AsyncMock(return_value=httpx.Response(200, json=VALID_CHALLENGE))

    async def provider_request(_, request):
        assert request.method == "POST"
        assert str(request.url) == turnstile.SITEVERIFY_URL
        return await provider(request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", provider_request)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with DatabaseSession(engine, expire_on_commit=False) as database:
            database.add_all([
                User(id="referrer", email="referrer@example.com", display_name="Referrer",
                     password_hash=referrer_password_hash, referral_code="REFERRER"),
                Wallet(user_id="referrer", tickets_1=8),
            ])
            database.commit()
            db = AsyncMock(spec=AsyncSession, wraps=database)

            async def test_database():
                yield db

            monkeypatch.setitem(main.app.dependency_overrides, get_db, test_database)
            yield SimpleNamespace(database=database, db=db, provider=provider)
    finally:
        main.auth_attempts.clear()
        engine.dispose()


def client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url=FRONTEND_ORIGIN)


@pytest.mark.parametrize("enabled", [False, True])
async def test_signup_config_discloses_only_site_key_and_disables_caching(signup_app, monkeypatch, enabled):
    monkeypatch.setattr(main, "settings", settings_for_signup(enabled=enabled))
    async with client() as api:
        response = await api.get("/api/auth/signup-config")
    assert response.status_code == 200
    assert response.json() == {"turnstile_site_key": SITE_KEY if enabled else None}
    assert response.headers["Cache-Control"] == "no-store"
    assert SECRET_KEY not in response.text
    signup_app.provider.assert_not_awaited()
    signup_app.db.execute.assert_not_awaited()


@pytest.mark.parametrize("overrides", [
    {"turnstile_secret_key": None}, {"turnstile_site_key": None}, {"frontend_origin": "no-hostname"},
    {"turnstile_site_key": " "}, {"turnstile_secret_key": " "},
])
def test_invalid_turnstile_configuration_is_rejected_without_showing_secret(overrides):
    with pytest.raises(ValidationError) as error:
        config.Settings(_env_file=None, **({"turnstile_site_key": SITE_KEY, "turnstile_secret_key": SECRET_KEY} | overrides))
    assert SECRET_KEY not in str(error.value)


@pytest.mark.parametrize("token", [None, "", "  "])
async def test_required_challenge_blocks_signup_before_database_or_provider(signup_app, token):
    async with client() as api:
        response = await api.post("/api/auth/register", json=PAYLOAD | {"turnstile_token": token})
    assert response.status_code == 400
    assert "التحقق" in response.json()["detail"]
    assert "Set-Cookie" not in response.headers
    signup_app.provider.assert_not_awaited()
    signup_app.db.execute.assert_not_awaited()
    signup_app.db.add.assert_not_called()


async def test_oversized_challenge_is_rejected_without_echoing_it(signup_app):
    token = "fixture-token-" * 200
    async with client() as api:
        response = await api.post("/api/auth/register", json=PAYLOAD | {"turnstile_token": token})
    assert response.status_code == 422
    assert token not in response.text
    signup_app.provider.assert_not_awaited()
    signup_app.db.execute.assert_not_awaited()


@pytest.mark.parametrize("challenge", [
    VALID_CHALLENGE | {"success": False, "error-codes": ["timeout-or-duplicate"]},
    VALID_CHALLENGE | {"success": 1},
    VALID_CHALLENGE | {"hostname": "other.example.com"},
    VALID_CHALLENGE | {"action": "login"},
    {"success": True},
])
async def test_unverified_or_wrongly_scoped_challenge_leaves_accounts_and_rewards_untouched(signup_app, challenge):
    signup_app.provider.return_value = httpx.Response(200, json=challenge)
    async with client() as api:
        response = await api.post("/api/auth/register", json=PAYLOAD)
    assert response.status_code == 400
    assert "Set-Cookie" not in response.headers
    assert signup_app.database.get(Wallet, "referrer").tickets_1 == 8
    signup_app.provider.assert_awaited_once()
    signup_app.db.execute.assert_not_awaited()
    signup_app.db.add.assert_not_called()


@pytest.mark.parametrize("upstream_response", [
    httpx.Response(502, text=SECRET_KEY), httpx.Response(302, headers={"Location": "https://other.example.com/"}),
    httpx.Response(200, content=b"malformed"), httpx.Response(200, json=[]),
])
async def test_siteverify_unavailability_fails_closed(signup_app, upstream_response):
    signup_app.provider.return_value = upstream_response
    async with client() as api:
        response = await api.post("/api/auth/register", json=PAYLOAD)
    assert response.status_code == 503
    assert response.json()["detail"] == turnstile.VERIFY_UNAVAILABLE
    assert SECRET_KEY not in response.text
    signup_app.provider.assert_awaited_once()
    signup_app.db.execute.assert_not_awaited()
    signup_app.db.add.assert_not_called()


async def test_siteverify_deadline_cleans_up_inflight_token(signup_app, monkeypatch):
    monkeypatch.setattr(turnstile, "VERIFY_TIMEOUT_SECONDS", .01)

    async def delayed_verification(_):
        await asyncio.sleep(1)

    signup_app.provider.side_effect = delayed_verification
    async with client() as api:
        response = await api.post("/api/auth/register", json=PAYLOAD)
        assert response.status_code == 503
        signup_app.db.execute.assert_not_awaited()
        signup_app.provider.side_effect = None
        monkeypatch.setattr(turnstile, "VERIFY_TIMEOUT_SECONDS", 5)
        retried = await api.post("/api/auth/register", json=PAYLOAD)
    assert retried.status_code == 201


async def test_valid_challenge_enables_signup_once_and_keeps_rewards(signup_app):
    async with client() as api:
        response = await api.post("/api/auth/register", json=PAYLOAD)
        # An eventually consistent provider might still report success on a replay.
        replayed = await api.post("/api/auth/register", json=PAYLOAD | {"email": "replay@example.com"})
    assert response.status_code == 201 and replayed.status_code == 400
    assert security.COOKIE_NAME in response.cookies
    signup_app.provider.assert_awaited_once()
    request = signup_app.provider.await_args_list[0].args[0]
    assert parse_qs(request.content.decode()) == {"secret": [SECRET_KEY], "response": [PAYLOAD["turnstile_token"]]}
    wallet = signup_app.database.get(Wallet, response.json()["id"])
    assert wallet.tickets_1 == 50 and wallet.balance_micros == 0
    assert signup_app.database.get(Wallet, "referrer").tickets_1 == 11
    assert signup_app.database.scalar(select(func.count()).select_from(ReferralReward)) == 1
    assert signup_app.database.scalar(select(func.count()).select_from(Session)) == 1
    assert signup_app.database.scalar(select(func.count()).select_from(User)) == 2


async def test_tracking_limit_never_evicts_accepted_tokens_before_expiry(signup_app, monkeypatch):
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(turnstile, "monotonic", lambda: clock.now)
    monkeypatch.setattr(turnstile, "TOKEN_TRACKING_LIMIT", 1)
    newcomer = PAYLOAD | {"email": "another-player@example.com", "turnstile_token": "fresh-challenge"}
    async with client() as api:
        assert (await api.post("/api/auth/register", json=PAYLOAD)).status_code == 201
        clock.now += 299
        assert (await api.post("/api/auth/register", json=newcomer)).status_code == 503
        assert (await api.post("/api/auth/register", json=PAYLOAD | {"email": "replay@example.com"})).status_code == 400
        signup_app.provider.assert_awaited_once()
        clock.now += 1
        assert (await api.post("/api/auth/register", json=newcomer)).status_code == 201
    assert signup_app.provider.await_count == 2


async def test_concurrent_submission_of_the_same_token_uses_siteverify_once(signup_app):
    started, release = asyncio.Event(), asyncio.Event()

    async def verify_once(_):
        started.set()
        await release.wait()
        return httpx.Response(200, json=VALID_CHALLENGE)

    signup_app.provider.side_effect = verify_once
    async with client() as api:
        request = asyncio.create_task(api.post("/api/auth/register", json=PAYLOAD))
        try:
            await asyncio.wait_for(started.wait(), timeout=1)
            duplicate = await api.post("/api/auth/register", json=PAYLOAD | {"email": "duplicate@example.com"})
            assert duplicate.status_code == 400
            signup_app.db.execute.assert_not_awaited()
        finally:
            release.set()
            original = await request
    assert original.status_code == 201
    signup_app.provider.assert_awaited_once()


async def test_enable_turnstile_on_signup_only_login_still_works(signup_app):
    async with client() as api:
        response = await api.post("/api/auth/login", json={"identifier": "referrer@example.com", "password": "referrer-password"})
    assert response.status_code == 200
    assert security.COOKIE_NAME in response.cookies
    signup_app.provider.assert_not_awaited()
