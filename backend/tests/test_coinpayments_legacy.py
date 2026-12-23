import hmac
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.parse import urlencode
from uuid import uuid4
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import create_engine, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session as DatabaseSession

from app import payment_routes
from app.coinpayments_legacy import CHECKOUT_URL, IPN_PATH, authentic_ipn, checkout_document, deposit_reference, legacy_merchant_for, parse_ipn
from app.config import Settings
from app.database import Base, get_db
from app.models import AppSetting, AuditEvent, Deposit, LedgerEntry, ReferralReward, Session, User, Wallet
from app.security import COOKIE_NAME, hash_token

MERCHANT = "0123456789abcdef0123456789abcdef"
SECRET = "placeholder-ipn-secret"
ORIGIN = "https://example.test"


@pytest.fixture
def settings():
    return Settings(frontend_origin=ORIGIN, session_cookie_secure=True, live_payments_enabled=True,
                    coinpayments_merchant_id=MERCHANT, coinpayments_ipn_secret=SECRET)


def notification(configuration, deposit_id, user_id="player", amount_cents=1001, **overrides):
    fields = {
        "merchant": MERCHANT, "ipn_mode": "hmac", "ipn_version": "1.0", "ipn_type": "button",
        "ipn_id": "notification-123", "txn_id": "transaction-123", "invoice": deposit_id,
        "custom": deposit_reference(configuration, deposit_id, user_id, amount_cents), "status": "100",
        "currency1": "USD", "currency2": "BTC", "amount1": "10.01", "amount2": "0.00015",
        "subtotal": "10.01", "item_amount": "10.01", "quantity": "1", "tax": "0", "shipping": "0",
    }
    fields.update(overrides)
    return urlencode(fields).encode()


def test_legacy_config_requires_secure_complete_merchant_configuration(settings):
    assert legacy_merchant_for(settings) is not None
    for changes in ({"live_payments_enabled": False}, {"session_cookie_secure": False},
                    {"coinpayments_merchant_id": "invalid"}, {"coinpayments_ipn_secret": None},
                    {"frontend_origin": "http://example.test"}):
        assert legacy_merchant_for(settings.model_copy(update=changes)) is None


def test_legacy_ipn_uses_raw_hmac_and_checks_exact_order(settings):
    merchant = legacy_merchant_for(settings)
    identity = str(uuid4())
    body = notification(merchant, identity)
    signature = hmac.digest(SECRET.encode(), body, "sha512").hex()
    assert authentic_ipn(merchant, signature, body)
    assert not authentic_ipn(merchant, signature, body + b" ")
    assert not authentic_ipn(merchant, "invalid", body)
    assert parse_ipn(merchant, body).fully_paid
    assert parse_ipn(merchant, notification(merchant, identity, status="2")).fully_paid
    for changes in ({"status": "1"}, {"received_amount": "0.00014"}, {"received_amount": "NaN"},
                    {"currency1": "EUR"}, {"quantity": "2"}, {"item_amount": "1.00"},
                    {"tax": "1.00"}, {"amount1": "10.010001"}):
        assert not parse_ipn(merchant, notification(merchant, identity, **changes)).fully_paid
    for changes in ({"merchant": "different"}, {"custom": ""}, {"ipn_type": "deposit"}):
        with pytest.raises(ValueError):
            parse_ipn(merchant, notification(merchant, identity, **changes))
    with pytest.raises(ValueError):
        parse_ipn(merchant, body + b"&amount1=1.00")


class HiddenFields(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fields = {}
        self.action = None

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "form":
            self.action = values["action"]
        if tag == "input" and values.get("type") == "hidden":
            self.fields[values["name"]] = values["value"]


def test_legacy_checkout_is_posted_to_provider_without_secret(settings):
    merchant = legacy_merchant_for(settings)
    identity = str(uuid4())
    document, policy = checkout_document(merchant, identity, "player", 1001)
    form = HiddenFields()
    form.feed(document)
    assert form.action == CHECKOUT_URL
    assert form.fields["merchant"] == MERCHANT
    assert form.fields["cmd"] == "_pay" and form.fields["currency"] == "USD"
    assert form.fields["amountf"] == "10.01" and form.fields["quantity"] == "1"
    assert form.fields["allow_amount"] == form.fields["allow_quantity"] == "0"
    assert form.fields["ipn_url"] == ORIGIN + IPN_PATH
    assert form.fields["invoice"] == identity
    assert form.fields["custom"] == deposit_reference(merchant, identity, "player", 1001)
    assert SECRET not in document and SECRET not in policy
    assert "frame-ancestors 'none'" in policy


@pytest.fixture
def legacy_app(settings, monkeypatch):
    app = FastAPI()
    app.include_router(payment_routes.router)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    monkeypatch.setattr(payment_routes, "get_settings", lambda: settings)
    with DatabaseSession(engine, expire_on_commit=False) as database:
        db = AsyncMock(spec=AsyncSession, wraps=database)

        async def test_database():
            return db

        async def transaction(work):
            try:
                value = await work(db)
                database.commit()
                return value
            except Exception:
                database.rollback()
                raise

        monkeypatch.setattr(payment_routes, "run_transaction", transaction)
        app.dependency_overrides[get_db] = test_database
        expires = datetime.now(timezone.utc) + timedelta(hours=1)
        database.add_all([
            User(id="referrer", display_name="Referrer", password_hash="hash", referral_code="REF"),
            User(id="player", display_name="Player", password_hash="hash", referral_code="PLAYER", referred_by_id="referrer"),
            User(id="other", display_name="Other", password_hash="hash", referral_code="OTHER"),
            User(id="ops", display_name="Operator", password_hash="hash", referral_code="OPS", role="admin"),
            Wallet(user_id="referrer", tickets_10=0, spins=0), Wallet(user_id="player"), Wallet(user_id="other"),
            Session(user_id="player", token_hash=hash_token("player-token"), expires_at=expires),
            Session(user_id="other", token_hash=hash_token("other-token"), expires_at=expires),
            Session(user_id="ops", token_hash=hash_token("admin-token"), expires_at=expires),
        ])
        database.commit()
        yield app, database, legacy_merchant_for(settings)
    engine.dispose()


async def start_deposit(client, amount=1001, request_key=None):
    response = await client.post("/api/deposits/coinpayments", json={"amount_cents": amount, "idempotency_key": request_key or str(uuid4())})
    assert response.status_code == 201
    return response.json()


async def post_notification(client, body, signature=None):
    signature = signature or hmac.digest(SECRET.encode(), body, "sha512").hex()
    return await client.post(IPN_PATH, content=body, headers={"Content-Type": "application/x-www-form-urlencoded", "HMAC": signature})


async def test_authenticated_checkout_and_duplicate_confirmations_credit_once(legacy_app):
    app, database, merchant = legacy_app
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN, cookies={COOKIE_NAME: "player-token"}) as client:
        request_key = str(uuid4())
        row = await start_deposit(client, request_key=request_key)
        assert row["status"] == "pending" and row["mode"] == "live"
        assert row["checkout_url"] == merchant.checkout_url(row["id"])
        assert (await start_deposit(client, request_key=request_key))["id"] == row["id"]
        checkout = await client.get(row["checkout_url"] + "?amount_cents=1")
        assert checkout.status_code == 200 and "no-store" in checkout.headers["cache-control"]
        form = HiddenFields()
        form.feed(checkout.text)
        assert form.fields["amountf"] == "10.01" and SECRET not in checkout.text
        client.cookies.set(COOKIE_NAME, "other-token")
        assert (await client.get(row["checkout_url"])).status_code == 404
        client.cookies.clear()
        assert (await client.get(row["checkout_url"])).status_code == 401
        body = notification(merchant, row["id"])
        assert (await post_notification(client, body, "0" * 128)).status_code == 401
        assert (await post_notification(client, body)).status_code == 200
        assert (await post_notification(client, body)).status_code == 200
        assert (await post_notification(client, notification(merchant, row["id"], status="0"))).status_code == 200
    wallet, user = database.get(Wallet, "player"), database.get(User, "player")
    referrer_wallet = database.get(Wallet, "referrer")
    assert wallet.balance_micros == 10_010_000 and wallet.hosted_deposit_micros == 0
    assert user.has_funded and user.referral_activated_at is not None
    assert (referrer_wallet.tickets_10, referrer_wallet.spins) == (5, 5)
    assert database.scalar(select(func.count(ReferralReward.id))) == 1
    entries = database.scalars(select(LedgerEntry)).all()
    assert len(entries) == 1 and entries[0].mode == "live" and entries[0].kind == "coinpayments_deposit"
    assert entries[0].amount_micros == 10_010_000
    assert database.scalar(select(func.count(AuditEvent.id)).where(AuditEvent.action == "deposit.hosted_settlement")) == 1


async def test_legacy_rejects_mismatches_and_transaction_reuse(legacy_app):
    app, database, merchant = legacy_app
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN, cookies={COOKIE_NAME: "player-token"}) as client:
        first = await start_deposit(client)
        bad = notification(merchant, first["id"], received_amount="0.00001")
        assert (await post_notification(client, bad)).status_code == 200
        assert database.get(Deposit, first["id"]).status == "needs_review"
        assert database.get(Wallet, "player").balance_micros == 0
        assert (await post_notification(client, notification(merchant, first["id"]))).status_code == 200
        second = await start_deposit(client)
        assert (await post_notification(client, notification(merchant, second["id"]))).status_code == 409
        assert database.get(Wallet, "player").balance_micros == 10_010_000
        assert database.get(Deposit, second["id"]).status == "pending"
        third = await start_deposit(client)
        wrong_token = notification(merchant, third["id"], txn_id="transaction-456", custom="0" * 64)
        assert (await post_notification(client, wrong_token)).status_code == 409
        duplicates = notification(merchant, third["id"], txn_id="transaction-456") + b"&invoice=" + third["id"].encode()
        assert (await post_notification(client, duplicates)).status_code == 400
        assert database.get(Deposit, third["id"]).provider_invoice_id is None
        assert not database.get(User, "other").has_funded


async def test_provider_reversal_is_flagged_without_repeat_credit(legacy_app):
    app, database, merchant = legacy_app
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN, cookies={COOKIE_NAME: "player-token"}) as client:
        row = await start_deposit(client)
        completed = notification(merchant, row["id"])
        assert (await post_notification(client, completed)).status_code == 200
        reversed_payment = notification(merchant, row["id"], status="-2")
        assert (await post_notification(client, reversed_payment)).status_code == 200
        assert (await post_notification(client, reversed_payment)).status_code == 200
        assert (await post_notification(client, completed)).status_code == 200
        assert database.get(Deposit, row["id"]).status == "needs_review"
        assert database.get(Wallet, "player").balance_micros == 10_010_000
        assert database.scalar(select(func.count(AuditEvent.id)).where(AuditEvent.action == "deposit.reversal_reported")) == 1
        assert database.scalar(select(func.count(LedgerEntry.id)).where(LedgerEntry.amount_micros == 0)) == 0


async def test_live_manual_credit_activates_funding_once_and_preserves_audit(legacy_app):
    app, database, _ = legacy_app
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN, cookies={COOKIE_NAME: "admin-token"}) as client:
        payload = {"amount_cents": 1000, "reason": "Confirmed manual funding", "idempotency_key": str(uuid4())}
        path = "/api/admin/users/player/wallet/adjustments"
        first = await client.post(path, json=payload)
        assert first.status_code == 201 and first.json()["balance_micros"] == 10_000_000
        assert (await client.post(path, json=payload)).json()["balance_micros"] == 10_000_000
    assert database.get(User, "player").has_funded
    assert database.get(Wallet, "player").balance_micros == 10_000_000
    assert database.get(Wallet, "referrer").tickets_10 == 5
    adjustment = database.scalar(select(LedgerEntry).where(LedgerEntry.kind == "admin_wallet_adjustment"))
    assert adjustment.mode == "live"
    assert database.scalar(select(func.count(ReferralReward.id))) == 1
    assert database.scalar(select(func.count(AuditEvent.id)).where(AuditEvent.action == "wallet.adjust_live")) == 1


async def test_manual_play_credit_is_explicit_idempotent_and_does_not_activate_funding(legacy_app):
    app, database, _ = legacy_app
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN,
                                 cookies={COOKIE_NAME: "admin-token"}) as client:
        path = "/api/admin/users/player/wallet/adjustments"
        payload = {"amount_cents": 1000, "balance_type": "bonus", "reason": "Promotional play credit",
                   "idempotency_key": str(uuid4())}
        first = await client.post(path, json=payload)
        assert first.status_code == 201
        assert first.json()["balance_micros"] == 0
        assert first.json()["bonus_balance_micros"] == 10_000_000
        assert (await client.post(path, json=payload)).json() == first.json()
        assert (await client.post(path, json={**payload, "balance_type": "cash"})).status_code == 409
        wallet = database.get(Wallet, "player")
        assert (wallet.balance_micros, wallet.bonus_balance_micros) == (0, 10_000_000)
        assert not database.get(User, "player").has_funded
        assert database.scalar(select(func.count(ReferralReward.id))) == 0
        # A debit from cash may not silently take play credit, or vice versa.
        debit = {**payload, "amount_cents": -1, "balance_type": "cash", "idempotency_key": str(uuid4())}
        assert (await client.post(path, json=debit)).status_code == 409
    adjustment = database.scalar(select(LedgerEntry).where(LedgerEntry.kind == "admin_wallet_adjustment"))
    assert adjustment.amount_micros == adjustment.bonus_amount_micros == 10_000_000
    assert adjustment.details["balance_type"] == "bonus"


async def test_withdrawal_metadata_remains_available_when_deposits_unconfigured(legacy_app, settings, monkeypatch):
    app, database, _ = legacy_app
    monkeypatch.setattr(payment_routes, "get_settings", lambda: settings.model_copy(update={"coinpayments_ipn_secret": None}))
    database.add(AppSetting(key="core", value={"withdrawal_fee_bps": 100, "min_withdrawal_cents": 700}))
    database.commit()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN, cookies={COOKIE_NAME: "player-token"}) as client:
        response = await client.get("/api/deposits")
        assert response.status_code == 200
        meta = response.json()
        assert meta["mode"] == "live" and meta["withdrawals_available"]
        assert meta["withdrawal_methods"]["coinpayments"]["available"]
        assert not meta["methods"]["coinpayments"]["available"]
        assert not meta["withdrawal_methods"]["agent"]["available"]
        assert meta["min_withdrawal_cents"] == 700 and meta["withdrawal_fee_bps"] == 100
