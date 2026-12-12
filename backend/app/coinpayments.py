from __future__ import annotations

import base64
import hmac
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import urlsplit
from uuid import UUID

import httpx

from .config import Settings

WEBHOOK_PATH = "/api/deposits/coinpayments/webhook"
PROVIDER_ORIGINS = {f"https://{region}-api.coinpayments.net" for region in "abc"}
INVOICE_PATH = "/api/v2/merchant/invoices"
MAX_WEBHOOK_BYTES = 256 * 1024
TERMINAL_EVENTS = {
    "invoicecompleted": ("completed", "completed"),
    "invoicecancelled": ("cancelled", "cancelled"),
    "invoicetimedout": ("timedout", "expired"),
}


@dataclass(frozen=True)
class Merchant:
    invoice_url: str
    client_id: str
    secret: str
    usd_currency_id: str
    webhook_url: str
    return_url: str


@dataclass(frozen=True)
class Notification:
    invoice_id: str
    deposit_id: str | None
    status: str
    amount_cents: int | None
    fully_paid: bool


class InvoiceUnavailable(Exception):
    pass


def merchant_for(settings: Settings) -> Merchant | None:
    origin = settings.coinpayments_api_origin
    client_id = settings.coinpayments_client_id
    secret = settings.coinpayments_client_secret
    currency = settings.coinpayments_usd_currency_id
    callback = settings.coinpayments_webhook_url
    if not settings.live_payments_enabled or not settings.session_cookie_secure:
        return None
    if origin not in PROVIDER_ORIGINS or not (client_id and secret and currency and callback):
        return None
    secret_value = secret.get_secret_value()
    if not secret_value.strip() or not re.fullmatch(r"[1-9][0-9]{0,15}", currency):
        return None
    try:
        UUID(client_id)
        callback_url = urlsplit(callback)
        frontend_url = urlsplit(settings.frontend_origin)
    except ValueError:
        return None
    if (
        callback_url.scheme != "https"
        or not callback_url.hostname
        or callback_url.username is not None
        or callback_url.path != WEBHOOK_PATH
        or callback_url.query
        or callback_url.fragment
        or frontend_url.scheme != "https"
        or not frontend_url.hostname
        or frontend_url.username is not None
        or frontend_url.path not in {"", "/"}
        or frontend_url.query
        or frontend_url.fragment
    ):
        return None
    return Merchant(f"{origin}{INVOICE_PATH}", client_id, secret_value, currency, callback, f"{settings.frontend_origin.rstrip('/')}/wallet")


def signature(method: str, url: str, client_id: str, timestamp: str, body: bytes, secret: str) -> str:
    message = f"\ufeff{method}{url}{client_id}{timestamp}".encode() + body
    return base64.b64encode(hmac.digest(secret.encode(), message, "sha256")).decode("ascii")


def authentic_notification(merchant: Merchant, client_id: str, timestamp: str, supplied: str, body: bytes, now: datetime) -> bool:
    if client_id != merchant.client_id or not re.fullmatch(r"[A-Za-z0-9+/]{43}=", supplied):
        return False
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", timestamp):
        return False
    try:
        sent_at = datetime.fromisoformat(timestamp).replace(tzinfo=timezone.utc)
    except ValueError:
        return False
    if abs((now - sent_at).total_seconds()) > 300:
        return False
    expected = signature("POST", merchant.webhook_url, client_id, timestamp, body, merchant.secret)
    return hmac.compare_digest(expected, supplied)


def trusted_checkout(url: object) -> bool:
    if not isinstance(url, str) or not url or len(url) > 2048 or any(char.isspace() for char in url):
        return False
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        return (
            parts.scheme == "https"
            and host.endswith(".coinpayments.net")
            and parts.username is None
            and parts.port in {None, 443}
        )
    except ValueError:
        return False


async def create_hosted_invoice(merchant: Merchant, deposit_id: str, amount_cents: int) -> tuple[str, str]:
    amount = f"{amount_cents // 100}.{amount_cents % 100:02d}"
    body = json.dumps({
        "currency": merchant.usd_currency_id,
        "items": [{"name": "Snakes wallet deposit", "quantity": {"value": 1, "type": "quantity"}, "amount": amount}],
        "amount": {"total": amount, "breakdown": {"subtotal": amount}},
        "isEmailDelivery": False,
        "poNumber": deposit_id,
        "customData": {"snakesDepositId": deposit_id},
        "successUrl": merchant.return_url,
        "cancelUrl": merchant.return_url,
        "webhooks": [{
            "notificationsUrl": merchant.webhook_url,
            "notifications": ["invoiceCompleted", "invoiceCancelled", "invoiceTimedOut"],
        }],
    }, separators=(",", ":")).encode()
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    headers = {
        "X-CoinPayments-Client": merchant.client_id,
        "X-CoinPayments-Timestamp": timestamp,
        "X-CoinPayments-Signature": signature("POST", merchant.invoice_url, merchant.client_id, timestamp, body, merchant.secret),
        "Content-Type": "application/json",
    }
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=False, trust_env=False) as client:
            response = await client.post(merchant.invoice_url, headers=headers, content=body)
            response.raise_for_status()
            invoices = response.json()["invoices"]
        if not isinstance(invoices, list) or len(invoices) != 1:
            raise ValueError("unexpected invoice count")
        invoice_id = invoices[0]["id"]
        checkout_url = invoices[0]["checkoutLink"]
        if not isinstance(invoice_id, str) or not re.fullmatch(r"[\w-]{1,128}", invoice_id) or not trusted_checkout(checkout_url):
            raise ValueError("invalid invoice data")
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
        raise InvoiceUnavailable from error
    return invoice_id, checkout_url


def exact_usd_cents(total: object) -> int | None:
    if not isinstance(total, str) or not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,18})?", total):
        return None
    cents = Decimal(total) * 100
    return int(cents) if cents == cents.to_integral_value() else None


def same_currency(value: object, currency: str) -> bool:
    return type(value) in {str, int} and str(value) == currency


def full_payment_evidence(invoice: dict, currency: str, invoice_id: str, cents: int) -> bool:
    payments = invoice.get("payments")
    if not isinstance(payments, list):
        return False
    for payment in payments:
        if not isinstance(payment, dict) or payment.get("invoiceId") != invoice_id:
            continue
        if str(payment.get("state", "")).casefold() != "completed":
            continue
        wallet = payment.get("hotWallet")
        native = wallet.get("nativeCurrency") if isinstance(wallet, dict) else None
        if not isinstance(native, dict) or not same_currency(native.get("id"), currency):
            continue
        # Require the USD subtotal in smallest units to match the invoice exactly.
        # Different or missing representations need merchant reconciliation.
        subtotal = wallet.get("paymentSubTotalInNativeCurrency")
        confirmed = wallet.get("confirmedAmountInNativeCurrency")
        if type(subtotal) is int and subtotal == cents and type(confirmed) is int and confirmed >= cents:
            return True
    return False


def parse_notification(merchant: Merchant, body: bytes) -> Notification | None:
    payload = json.loads(body)
    if not isinstance(payload, dict) or not isinstance(payload.get("type"), str):
        raise ValueError("invalid event")
    event = TERMINAL_EVENTS.get(payload["type"].casefold())
    if event is None:
        return None
    expected_state, status = event
    invoice = payload.get("invoice")
    if not isinstance(invoice, dict) or str(invoice.get("state", "")).casefold() != expected_state:
        raise ValueError("invoice state mismatch")
    invoice_id = invoice.get("id")
    if not isinstance(invoice_id, str) or not re.fullmatch(r"[\w-]{1,128}", invoice_id):
        raise ValueError("invalid invoice ID")
    if invoice.get("merchantClientId") != merchant.client_id:
        raise ValueError("invoice integration mismatch")
    custom_data = invoice.get("customData")
    local_id = custom_data.get("snakesDepositId") if isinstance(custom_data, dict) else None
    if isinstance(local_id, str):
        try:
            local_id = str(UUID(local_id))
        except ValueError:
            raise ValueError("invalid deposit reference") from None
    else:
        local_id = None
    amount = invoice.get("amount")
    cents = exact_usd_cents(amount.get("total")) if isinstance(amount, dict) and same_currency(amount.get("currencyId"), merchant.usd_currency_id) else None
    fully_paid = status == "completed" and cents is not None and full_payment_evidence(invoice, merchant.usd_currency_id, invoice_id, cents)
    return Notification(invoice_id, local_id, status, cents, fully_paid)
