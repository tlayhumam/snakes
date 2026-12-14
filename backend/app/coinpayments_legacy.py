from __future__ import annotations

import hmac
import re
from dataclasses import dataclass
from decimal import Decimal
from html import escape
from secrets import token_urlsafe
from urllib.parse import parse_qsl, urlsplit
from uuid import UUID

from .coinpayments import exact_usd_cents
from .config import Settings

IPN_PATH = "/api/deposits/coinpayments/ipn"
CHECKOUT_PATH = "/api/deposits/coinpayments/{deposit_id}/checkout"
CHECKOUT_URL = "https://legacy.coinpayments.net/index.php"


@dataclass(frozen=True)
class LegacyMerchant:
    merchant_id: str
    secret: str
    frontend_origin: str

    @property
    def ipn_url(self) -> str:
        return self.frontend_origin + IPN_PATH

    def checkout_url(self, deposit_id: str) -> str:
        return self.frontend_origin + CHECKOUT_PATH.format(deposit_id=deposit_id)


@dataclass(frozen=True)
class LegacyNotification:
    transaction_id: str
    deposit_id: str
    reference: str
    status: str
    amount_cents: int | None
    fully_paid: bool


def legacy_merchant_for(settings: Settings) -> LegacyMerchant | None:
    merchant_id = settings.coinpayments_merchant_id
    secret = settings.coinpayments_ipn_secret
    if not settings.live_payments_enabled or not settings.session_cookie_secure:
        return None
    if not merchant_id or not re.fullmatch(r"[a-fA-F0-9]{32}", merchant_id) or secret is None:
        return None
    secret_value = secret.get_secret_value()
    if not secret_value.strip():
        return None
    try:
        origin = urlsplit(settings.frontend_origin)
    except ValueError:
        return None
    if (
        origin.scheme != "https" or not origin.hostname or origin.username is not None
        or origin.password is not None or origin.path not in {"", "/"} or origin.query or origin.fragment
    ):
        return None
    return LegacyMerchant(merchant_id.lower(), secret_value, settings.frontend_origin.rstrip("/"))


def authentic_ipn(merchant: LegacyMerchant, supplied: str, body: bytes) -> bool:
    if not re.fullmatch(r"[a-fA-F0-9]{128}", supplied):
        return False
    expected = hmac.digest(merchant.secret.encode(), body, "sha512").hex()
    return hmac.compare_digest(expected, supplied.lower())


def deposit_reference(merchant: LegacyMerchant, deposit_id: str, user_id: str, amount_cents: int) -> str:
    message = f"snickz-wallet:{deposit_id}:{user_id}:{amount_cents}".encode()
    return hmac.digest(merchant.secret.encode(), message, "sha256").hex()


def positive_coin_amount(value: str | None) -> Decimal | None:
    if value is None or not re.fullmatch(r"[0-9]{1,16}(?:\.[0-9]{1,18})?", value):
        return None
    amount = Decimal(value)
    return amount if amount > 0 else None


def parse_ipn(merchant: LegacyMerchant, body: bytes) -> LegacyNotification:
    try:
        fields = parse_qsl(body.decode("utf-8"), keep_blank_values=True, strict_parsing=True,
                           encoding="utf-8", errors="strict", max_num_fields=80)
    except (ValueError, UnicodeError):
        raise ValueError("invalid notification form") from None
    values = dict(fields)
    if len(values) != len(fields) or any("\x00" in key or "\x00" in value for key, value in fields):
        raise ValueError("ambiguous notification form")
    if (
        values.get("merchant") != merchant.merchant_id or values.get("ipn_mode") != "hmac"
        or values.get("ipn_type") != "button" or values.get("ipn_version") != "1.0"
    ):
        raise ValueError("notification merchant or type mismatch")
    transaction_id = values.get("txn_id", "")
    if not re.fullmatch(r"[a-zA-Z0-9-]{1,128}", transaction_id):
        raise ValueError("invalid transaction ID")
    if not values.get("ipn_id") or len(values["ipn_id"]) > 128:
        raise ValueError("invalid notification ID")
    try:
        deposit_id = str(UUID(values.get("invoice", "")))
    except ValueError:
        raise ValueError("invalid deposit reference") from None
    reference = values.get("custom", "")
    if not re.fullmatch(r"[a-f0-9]{64}", reference):
        raise ValueError("invalid deposit token")
    raw_status = values.get("status", "")
    if not re.fullmatch(r"-?[0-9]{1,6}", raw_status):
        raise ValueError("invalid payment status")
    status_code = int(raw_status)
    status = "completed" if status_code >= 100 or status_code == 2 else "pending"
    if status_code < 0:
        status = "reversed" if status_code == -2 else "cancelled"
    cents = exact_usd_cents(values.get("amount1")) if values.get("currency1") == "USD" else None
    exact_order = (
        cents is not None and exact_usd_cents(values.get("subtotal")) == cents
        and exact_usd_cents(values.get("item_amount")) == cents and values.get("quantity") == "1"
        and exact_usd_cents(values.get("tax")) == 0 and exact_usd_cents(values.get("shipping")) == 0
    )
    expected_coins = positive_coin_amount(values.get("amount2"))
    received_coins = positive_coin_amount(values.get("received_amount"))
    currency = values.get("currency2", "")
    fully_paid = (
        status == "completed" and exact_order and bool(re.fullmatch(r"[A-Z0-9.]{2,20}", currency))
        and expected_coins is not None
        and ("received_amount" not in values or received_coins is not None and received_coins >= expected_coins)
    )
    return LegacyNotification(transaction_id, deposit_id, reference, status, cents, fully_paid)


def checkout_document(merchant: LegacyMerchant, deposit_id: str, user_id: str, amount_cents: int) -> tuple[str, str]:
    amount = f"{amount_cents // 100}.{amount_cents % 100:02d}"
    fields = {
        "cmd": "_pay", "reset": "1", "merchant": merchant.merchant_id,
        "currency": "USD", "amountf": amount, "quantity": "1", "allow_quantity": "0",
        "allow_amount": "0", "allow_currency": "0", "want_shipping": "0",
        "shippingf": "0", "taxf": "0", "item_name": "SNICKZ wallet top-up", "item_number": "snickz-wallet",
        "invoice": deposit_id, "custom": deposit_reference(merchant, deposit_id, user_id, amount_cents),
        "ipn_url": merchant.ipn_url, "success_url": merchant.frontend_origin + "/wallet",
        "cancel_url": merchant.frontend_origin + "/wallet",
    }
    controls = "".join(f'<input type="hidden" name="{escape(key, quote=True)}" value="{escape(value, quote=True)}">'
                       for key, value in fields.items())
    nonce = token_urlsafe(24)
    document = (
        '<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"><title>CoinPayments | SNICKZ</title></head>'
        '<body><main><h1>الانتقال إلى CoinPayments</h1><p>أكمل الدفع لإضافة الرصيد إلى محفظتك.</p>'
        f'<form method="post" action="{CHECKOUT_URL}">{controls}'
        '<button type="submit">متابعة الدفع</button></form></main>'
        f'<script nonce="{nonce}">document.forms[0].submit();</script></body></html>'
    )
    policy = (
        f"default-src 'none'; script-src 'nonce-{nonce}'; form-action https://legacy.coinpayments.net; "
        "base-uri 'none'; frame-ancestors 'none'"
    )
    return document, policy
