import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from app import coinpayments, payment_routes
from app.coinpayments import Notification, authentic_notification, merchant_for, parse_notification, signature
from app.config import Settings
from app.domain import MICROS_PER_CENT
from app.models import AuditEvent, LedgerEntry, User

CLIENT = "4f8b9d2e-1234-5678-9abc-def012345678"
DEPOSIT = "3c2a4292-c187-4152-b63a-da693fdb781b"
CALLBACK = "https://example.test/api/deposits/coinpayments/webhook"
NOW = datetime(2026, 12, 12, 11, 45, 0, tzinfo=timezone.utc)
TIMESTAMP = "2026-12-12T11:45:00"


@pytest.fixture
def merchant():
    settings = Settings(
        live_payments_enabled=True,
        session_cookie_secure=True,
        frontend_origin="https://example.test",
        coinpayments_api_origin="https://a-api.coinpayments.net",
        coinpayments_client_id=CLIENT,
        coinpayments_client_secret="sample-secret",
        coinpayments_usd_currency_id="42",
        coinpayments_webhook_url=CALLBACK,
    )
    config = merchant_for(settings)
    assert config is not None
    return config


def event_payload(*, amount="10.01", confirmed=1001, currency=42, state="Completed", event="InvoiceCompleted"):
    return json.dumps({
        "type": event,
        "invoice": {
            "id": "invoice-123",
            "state": state,
            "merchantClientId": CLIENT,
            "customData": {"snakesDepositId": DEPOSIT},
            "amount": {"currencyId": currency, "total": amount},
            "payments": [{
                "invoiceId": "invoice-123",
                "state": "Completed",
                "hotWallet": {
                    "nativeCurrency": {"id": 42},
                    "paymentSubTotalInNativeCurrency": 1001,
                    "confirmedAmountInNativeCurrency": confirmed,
                },
            }],
        },
    }).encode()


def test_unconfigured_and_demo_environment_fail_closed():
    assert merchant_for(Settings(live_payments_enabled=False)) is None
    assert merchant_for(Settings(live_payments_enabled=True, session_cookie_secure=True)) is None


def test_signature_uses_exact_callback_timestamp_and_bytes(merchant):
    body = event_payload()
    supplied = signature("POST", CALLBACK, CLIENT, TIMESTAMP, body, "sample-secret")
    assert authentic_notification(merchant, CLIENT, TIMESTAMP, supplied, body, NOW)
    assert not authentic_notification(merchant, CLIENT, TIMESTAMP, supplied, body + b" ", NOW)
    assert not authentic_notification(merchant, CLIENT, TIMESTAMP, supplied, body, NOW + timedelta(seconds=301))
    assert not authentic_notification(merchant, CLIENT.upper(), TIMESTAMP, supplied, body, NOW)
    assert not authentic_notification(merchant, CLIENT, TIMESTAMP, supplied + "!", body, NOW)


def test_exact_usd_and_full_payment_required(merchant):
    confirmed = parse_notification(merchant, event_payload())
    assert confirmed == Notification("invoice-123", DEPOSIT, "completed", 1001, True)
    assert not parse_notification(merchant, event_payload(confirmed=1000)).fully_paid
    assert not parse_notification(merchant, event_payload(amount="10.010001")).fully_paid
    assert not parse_notification(merchant, event_payload(currency=43)).fully_paid
    assert not parse_notification(merchant, event_payload(amount="1.00")).fully_paid
    assert parse_notification(merchant, event_payload(state="Paid", event="InvoicePaid")) is None


@pytest.mark.asyncio
async def test_hosted_request_sends_exact_amount_and_no_payment_object(monkeypatch, merchant):
    def respond(request):
        body = json.loads(request.content)
        assert str(request.url) == merchant.invoice_url
        assert body["amount"] == {"total": "10.01", "breakdown": {"subtotal": "10.01"}}
        assert body["poNumber"] == DEPOSIT
        assert body["webhooks"][0]["notificationsUrl"] == CALLBACK
        assert "payment" not in body
        assert request.headers["X-CoinPayments-Signature"] == signature(
            "POST", merchant.invoice_url, CLIENT, request.headers["X-CoinPayments-Timestamp"], request.content, merchant.secret,
        )
        return httpx.Response(200, json={"invoices": [{
            "id": "invoice-123", "checkoutLink": "https://a-checkout.coinpayments.net/checkout/?invoice=123",
        }]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(coinpayments.httpx, "AsyncClient", lambda **_: client)
    invoice_id, checkout_url = await coinpayments.create_hosted_invoice(merchant, DEPOSIT, 1001)
    assert invoice_id == "invoice-123"
    assert checkout_url.startswith("https://a-checkout.coinpayments.net/")
    assert not coinpayments.trusted_checkout("https://a-checkout.coinpayments.net.evil.example/")


class FakeDatabase:
    def __init__(self):
        self.deposit = SimpleNamespace(
            id=DEPOSIT, status="pending", provider_invoice_id="invoice-123", user_id="user-1",
            amount_micros=1001 * MICROS_PER_CENT,
        )
        self.wallet = SimpleNamespace(balance_micros=9800, hosted_deposit_micros=0)
        self.user = SimpleNamespace(id="user-1", has_funded=False, referred_by_id=None, referral_activated_at=None)
        self.events = []

    async def scalar(self, query):
        if query.column_descriptions[0].get("entity") is LedgerEntry:
            return next((row for row in self.events if isinstance(row, LedgerEntry)), None)
        return self.deposit

    async def get(self, model, key, *, with_for_update):
        assert model is User and key == "user-1" and with_for_update
        return self.user

    async def execute(self, query):
        return SimpleNamespace(scalar_one=lambda: self.user)

    def add(self, event):
        self.events.append(event)


@pytest.mark.asyncio
async def test_settlement_credits_spendable_balance_once(monkeypatch):
    db = FakeDatabase()

    async def lock_wallet(db, user_id):
        assert user_id == "user-1"
        return db.wallet

    monkeypatch.setattr(payment_routes, "locked_wallet", lock_wallet)
    event = Notification("invoice-123", DEPOSIT, "completed", 1001, True)
    await payment_routes.apply_notification(db, event)
    await payment_routes.apply_notification(db, event)
    assert db.deposit.status == "completed"
    assert db.wallet.hosted_deposit_micros == 0
    assert db.wallet.balance_micros == 9800 + 1001 * MICROS_PER_CENT
    assert db.user.has_funded
    assert len([row for row in db.events if isinstance(row, AuditEvent)]) == 1
    assert len([row for row in db.events if isinstance(row, LedgerEntry)]) == 1


@pytest.mark.asyncio
async def test_settlement_holds_conflicts_for_review():
    db = FakeDatabase()
    with pytest.raises(HTTPException) as error:
        await payment_routes.apply_notification(db, Notification("invoice-wrong", DEPOSIT, "completed", 1001, True))
    assert error.value.status_code == 409
    await payment_routes.apply_notification(db, Notification("invoice-123", DEPOSIT, "completed", 1000, True))
    assert db.deposit.status == "needs_review"
    assert db.wallet.hosted_deposit_micros == 0
