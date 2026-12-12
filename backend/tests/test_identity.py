import re
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException, Response
from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.database import Base
from app.domain import MICROS_PER_DOLLAR
from app.main import app, register
from app.models import LedgerEntry, SnakeProfile, User, Wallet
from app.schemas import LoginInput, RegisterInput, SnakeInput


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
