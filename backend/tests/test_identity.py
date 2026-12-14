import re
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException, Response
from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app import economy, main
from app.database import Base
from app.domain import MICROS_PER_DOLLAR
from app.main import app, register
from app.models import LedgerEntry, Participant, Round, SnakeProfile, User, Wallet
from app.schemas import DRAWING_HEX_LENGTH, LoginInput, RegisterInput, SnakeInput


def test_registration_normalizes_international_phone_and_display_name():
    registration = RegisterInput(phone="٠٠٩٦٣ (٩٤٤) ١٢٣-٤٥٦", display_name="  نور   حمادة  ", password="strong-pass")
    assert registration.phone == "+963944123456"
    assert registration.display_name == "نور حمادة"
    assert registration.email is None
    assert LoginInput(identifier="+963 944 123 456", password="strong-pass").phone == registration.phone


def test_legacy_email_payloads_and_new_identifier_use_same_normalization():
    registration = RegisterInput(email="Player@Example.com", password="strong-pass")
    expected = "player@example.com"
    assert registration.email == expected
    assert LoginInput(email="PLAYER@Example.com", password="strong-pass").email == expected
    assert LoginInput(identifier="  Player@Example.com  ", password="strong-pass").email == expected


@pytest.mark.parametrize("contact", [
    {},
    {"phone": "0944123456"},
    {"phone": "+963944123456", "email": "player@example.com"},
])
def test_registration_requires_one_valid_contact(contact):
    with pytest.raises(ValidationError):
        RegisterInput(password="strong-pass", display_name="نور حمادة", **contact)


def test_phone_registration_requires_a_display_name():
    with pytest.raises(ValidationError):
        RegisterInput(password="strong-pass", phone="+963944123456")


def test_phone_and_email_accounts_have_distinct_public_snk_ids():
    engine = create_engine("sqlite://")
    User.__table__.create(engine)
    with Session(engine, expire_on_commit=False) as db:
        email_user = User(email="old@example.com", display_name="Old player", password_hash="hash", referral_code="OLD")
        phone_user = User(phone="+963944123456", display_name="New player", password_hash="hash", referral_code="NEW")
        db.add_all([email_user, phone_user])
        db.commit()
        assert email_user.snk_id != phone_user.snk_id
        for user in (email_user, phone_user):
            assert re.fullmatch(r"SNK-[0-9A-F]{24}", user.snk_id)


@pytest.mark.parametrize("route", ["/api/auth/register", "/api/auth/login"])
async def test_auth_validation_does_not_echo_password(route):
    password = "should-never-be-echoed"
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(route, json={"password": password})
    assert response.status_code == 422
    assert response.headers["Cache-Control"] == "no-store"
    assert password not in response.text
    assert "input" not in response.json()["detail"][0]


@pytest.mark.parametrize("contact", [{"email": "signup@example.com"}, {"phone": "+963944123456"}])
async def test_signup_grants_one_demo_dollar_plus_existing_bonuses(contact):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as database:
        db = AsyncMock(spec=AsyncSession, wraps=database)
        input_data = RegisterInput(**contact, display_name="New player", password="test-password")
        account = await register(input_data, Response(), db)
        wallet = database.get(Wallet, account["id"])
        assert account["bonus"] == {
            "balance_micros": MICROS_PER_DOLLAR, "tickets_1": 3, "spins": 3, "speed_boosts": 3,
        }
        assert account["has_funded"] is False
        assert wallet.balance_micros == MICROS_PER_DOLLAR
        assert wallet.hosted_deposit_micros == 0
        assert (wallet.tickets_1, wallet.spins, wallet.speed_boosts) == (3, 3, 3)
        assert database.get(SnakeProfile, account["id"]).primary_color == SnakeInput().primary == "#ffc238"

        with pytest.raises(HTTPException) as duplicate:
            await register(input_data, Response(), db)
        assert duplicate.value.status_code == 409
        ledger = database.scalars(select(LedgerEntry).where(LedgerEntry.user_id == account["id"])).one()
        assert ledger.kind == "registration_bonus"
        assert ledger.amount_micros == MICROS_PER_DOLLAR
        assert ledger.idempotency_key == f"registration:{account['id']}"
        assert wallet.balance_micros == MICROS_PER_DOLLAR


async def test_profile_history_and_leaderboard_use_recorded_round_results():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as database:
        db = AsyncMock(spec=AsyncSession, wraps=database)
        player = User(id="player", display_name="Player", password_hash="hash", referral_code="PLAYER")
        rival = User(id="rival", display_name="Rival", password_hash="hash", referral_code="RIVAL")
        database.add_all([
            player, rival, Wallet(user_id=player.id),
            SnakeProfile(user_id=rival.id, primary_color="#21ad72", secondary_color="#ffffff", pattern="bands"),
        ])
        start = datetime(2026, 12, 1, tzinfo=timezone.utc)
        for index in range(24):
            round_id = f"round-{index}"
            started_at = start + timedelta(minutes=2 * index)
            running = index == 23
            database.add(Round(
                id=round_id, tier_cents=10, started_at=started_at, state="running" if running else "complete",
                ended_at=None if running else started_at + timedelta(minutes=1),
            ))
            outcome = {21: "cashed_out", 22: "eliminated", 23: "alive"}.get(index, "survived")
            database.add(Participant(
                round_id=round_id, user_id=player.id, display_name=player.display_name, state=outcome,
                bounty_micros=50_000, platform_micros=50_000, round_score_micros=9_000 if index == 21 else 100,
                earnings_micros=9_000 if index == 21 else 0, kills={21: 4, 22: 1}.get(index, 0),
            ))
        database.add(Participant(
            round_id="round-22", user_id=rival.id, display_name=rival.display_name, state="cashed_out",
            bounty_micros=50_000, platform_micros=50_000, round_score_micros=45_000, earnings_micros=45_000, kills=2,
        ))
        database.commit()

        profile = await main.read_profile(Response(), player, db)
        assert profile["stats"] == {
            "rounds_played": 24, "completed_rounds": 23, "survived_rounds": 21, "cashed_out_rounds": 1,
            "round_time_seconds": 23 * 60, "kills": 5, "earnings_micros": 9_000, "earnings": "$0.009",
        }
        recent = profile["recent_rounds"]
        assert [row["id"] for row in recent] == [f"round-{index}" for index in range(22, 2, -1)]
        assert [row["outcome"] for row in recent[:3]] == ["eliminated", "cashed_out", "survived"]
        assert recent[0]["earnings_micros"] == 0
        assert recent[1]["ended_at"].tzinfo == timezone.utc
        assert recent[1]["earnings_micros"] == 9_000
        assert recent[1]["tier_cents"] == 10

        ranking = (await main.leaderboard(player, db))["rows"]
        assert [(row["rank"], row["snk_id"], row["earnings_micros"]) for row in ranking] == [
            (1, rival.snk_id, 45_000), (2, player.snk_id, 9_000),
        ]
        assert ranking[0]["snake"] == {"primary": "#21ad72", "secondary": "#ffffff", "pattern": "bands"}
        assert ranking[1]["snake"] == SnakeInput().model_dump(exclude_none=True)
        assert [row["round_score_micros"] for row in ranking] == [0, 2_100]


async def test_profile_saves_flags_and_drawings_and_legacy_patch_preserves_them():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as database:
        db = AsyncMock(spec=AsyncSession, wraps=database)
        player = User(id="player", display_name="Player", password_hash="hash", referral_code="PLAYER")
        database.add_all([player, Wallet(user_id=player.id)])
        database.commit()

        flag = {"kind": "flag", "country": "SY"}
        await main.save_snake(SnakeInput(design=flag), player, db)
        profile = await main.read_profile(Response(), player, db)
        assert profile["snake"]["design"] == flag

        pixels = "AB123F" * (DRAWING_HEX_LENGTH // 6)
        drawing = {"kind": "drawing", "pixels": pixels}
        await main.save_snake(SnakeInput(design=drawing), player, db)
        result = await main.save_snake(SnakeInput(primary="#cc2200"), player, db)
        assert result["design"] == {"kind": "drawing", "pixels": pixels.lower()}
        assert result["primary"] == "#cc2200"

        await main.save_snake(SnakeInput(design=None), player, db)
        profile = await main.read_profile(Response(), player, db)
        assert "design" not in profile["snake"]


@pytest.mark.parametrize("design", [
    {"kind": "flag", "country": "ZZ"},
    {"kind": "drawing", "pixels": "ffffff"},
    {"kind": "drawing", "pixels": "z" * DRAWING_HEX_LENGTH},
    {"kind": "drawing", "pixels": "f" * (DRAWING_HEX_LENGTH + 1)},
])
def test_snake_design_rejects_unsupported_flags_and_invalid_drawings(design):
    with pytest.raises(ValidationError):
        SnakeInput(design=design)


async def test_roulette_catalog_matches_weighted_spin_and_returns_authoritative_wallet(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as database:
        db = AsyncMock(spec=AsyncSession, wraps=database)
        player = User(id="player", display_name="Player", password_hash="hash", referral_code="PLAYER")
        database.add_all([player, Wallet(user_id=player.id, spins=2, balance_micros=1_000_000)])
        database.commit()

        def choose(rewards, *, weights, k):
            assert weights == [1, 1, .2, .1, .04, .01]
            assert k == 1
            return [rewards[2]]

        async def transaction(work):
            return await work(db)

        monkeypatch.setattr(economy.random, "choices", choose)
        monkeypatch.setattr(main, "run_transaction", transaction)
        response = Response()
        catalog = await main.roulette_catalog(response, player, db)
        assert response.headers["Cache-Control"] == "no-store"
        assert catalog["spins_remaining"] == 2
        assert len(catalog["rewards"]) == 6
        spin = await main.roulette(player)
        assert catalog["rewards"][2] == {"reward_type": spin["reward_type"], "reward_value": spin["reward_value"]}
        assert spin["wallet"]["spins"] == spin["spins_remaining"] == 1
        assert spin["wallet"]["balance_micros"] == 1_050_000
