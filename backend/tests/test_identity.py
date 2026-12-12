import re

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.main import app
from app.models import User
from app.schemas import LoginInput, RegisterInput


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
