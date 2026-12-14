from __future__ import annotations

import hmac
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_UP, localcontext
from typing import Literal
from urllib.parse import urlencode, urlsplit

import httpx

from .config import Settings

API_URL = "https://www.coinpayments.net/api.php"
UNITS_PER_COIN = 100_000_000
MICROS_PER_DOLLAR = 1_000_000
MAX_COIN_UNITS = 2**63 - 1
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
CURRENCY_PATTERN = re.compile(r"[A-Z0-9][A-Z0-9._-]{1,39}")
PROVIDER_ID_PATTERN = re.compile(r"[a-zA-Z0-9-]{1,128}")
Command = Literal["get_basic_info", "balances", "rates", "create_withdrawal", "get_withdrawal_info", "get_withdrawal_history"]


@dataclass(frozen=True)
class PayoutCredentials:
    public_key: str = field(repr=False)
    private_key: str = field(repr=False)


@dataclass(frozen=True)
class CoinRate:
    currency: str
    name: str
    rate_btc: Decimal
    tx_fee_units: int
    last_update: int
    is_fiat: bool
    status: str
    supports_wallet: bool
    requires_destination_tag: bool


@dataclass(frozen=True)
class PayoutQuote:
    currency: str
    gross_micros: int
    platform_fee_micros: int
    payout_micros: int
    coin_units: int
    network_fee_units: int
    net_coin_units: int
    quoted_at: int
    expires_at: int
    usd_per_coin: str

    @property
    def coin_amount(self) -> str:
        return format_coin_amount(self.coin_units)

    @property
    def network_fee(self) -> str:
        return format_coin_amount(self.network_fee_units)

    @property
    def net_coin_amount(self) -> str:
        return format_coin_amount(self.net_coin_units)


@dataclass(frozen=True)
class SubmittedWithdrawal:
    provider_id: str
    status: int
    amount_units: int


@dataclass(frozen=True)
class WithdrawalInfo:
    provider_id: str
    status: int
    currency: str
    amount_units: int
    address: str | None
    destination_tag: str | None
    transaction_id: str | None
    note: str | None = None
    created_at: int | None = None


class ProviderUnavailable(Exception):
    """The provider response could not establish the operation's outcome."""


class ProviderRejected(Exception):
    """The authenticated provider explicitly rejected the operation."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class QuoteUnavailable(ValueError):
    pass


def credentials_for(settings: Settings) -> PayoutCredentials | None:
    public_key = getattr(settings, "coinpayments_public_key", None)
    private = getattr(settings, "coinpayments_private_key", None)
    if not settings.live_payments_enabled or not settings.session_cookie_secure or not public_key or private is None:
        return None
    private_key = private.get_secret_value()
    if not re.fullmatch(r"[a-fA-F0-9]{64}", public_key) or not re.fullmatch(r"[a-fA-F0-9]{64}", private_key):
        return None
    return PayoutCredentials(public_key, private_key)


def format_coin_amount(units: int) -> str:
    if type(units) is not int or not 0 <= units <= MAX_COIN_UNITS:
        raise ValueError("invalid coin units")
    return f"{units // UNITS_PER_COIN}.{units % UNITS_PER_COIN:08d}"


def _decimal(value: object, *, positive: bool = False) -> Decimal:
    if not isinstance(value, (str, int, Decimal)) or isinstance(value, bool):
        raise ValueError("invalid decimal value")
    if isinstance(value, str) and not re.fullmatch(r"[0-9]{1,32}(?:\.[0-9]{1,32})?", value):
        raise ValueError("invalid decimal value")
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise ValueError("invalid decimal value") from None
    if not number.is_finite() or number < 0 or number > Decimal(10) ** 24 or positive and number == 0:
        raise ValueError("invalid decimal value")
    return number


def _integer(value: object, *, minimum: int = 0, maximum: int = MAX_COIN_UNITS) -> int:
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,24}", value):
        value = int(value)
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("invalid integer value")
    return value


def decimal_units(value: object, *, exact: bool = True) -> int:
    with localcontext() as context:
        context.prec = 64
        units = _decimal(value) * UNITS_PER_COIN
        whole = units.to_integral_value(rounding=ROUND_DOWN)
    if exact and units != whole:
        raise ValueError("coin amount exceeds supported precision")
    return _integer(int(whole))


def build_quote(
    rates: dict[str, CoinRate], *, currency: str, gross_micros: int, platform_fee_micros: int,
    now: int, ttl_seconds: int = 120, max_rate_age_seconds: int = 300,
) -> PayoutQuote:
    if (
        type(gross_micros) is not int or not 0 < gross_micros <= 10_000_000_000
        or type(platform_fee_micros) is not int or not 0 <= platform_fee_micros < gross_micros
        or type(now) is not int or now <= 0 or not 1 <= ttl_seconds <= 600
        or not 1 <= max_rate_age_seconds <= 3600
    ):
        raise QuoteUnavailable("invalid quote amount")
    usd, target = rates.get("USD"), rates.get(currency)
    if (
        usd is None or target is None or not usd.is_fiat or target.is_fiat or not target.supports_wallet
        or target.status != "online" or usd.status != "online"
        or any(rate.last_update > now + 60 or now - rate.last_update > max_rate_age_seconds for rate in (usd, target))
        or "testnet" in target.name.casefold()
    ):
        raise QuoteUnavailable("payout currency or rate unavailable")
    try:
        usd_rate = _decimal(usd.rate_btc, positive=True)
        target_rate = _decimal(target.rate_btc, positive=True)
        network_fee = _integer(target.tx_fee_units)
        with localcontext() as context:
            context.prec = 64
            units = (Decimal(gross_micros - platform_fee_micros) * usd_rate * UNITS_PER_COIN
                     / (MICROS_PER_DOLLAR * target_rate)).to_integral_value(rounding=ROUND_DOWN)
        units = _integer(int(units), minimum=1)
    except (ValueError, InvalidOperation, ArithmeticError):
        raise QuoteUnavailable("invalid payout rate") from None
    if units <= network_fee:
        raise QuoteUnavailable("payout amount does not cover the network fee")
    return PayoutQuote(currency, gross_micros, platform_fee_micros, gross_micros - platform_fee_micros,
                       units, network_fee, units - network_fee, now, now + ttl_seconds, format(target_rate / usd_rate, "f"))


def _rejection_code(message: str) -> str:
    normal = message.casefold()
    if "permission" in normal or "access denied" in normal:
        return "permission_denied"
    if "balance" in normal or "fund" in normal:
        return "insufficient_provider_balance"
    if "minimum" in normal:
        return "below_provider_minimum"
    if "address" in normal or "dest_tag" in normal:
        return "invalid_destination"
    if "key" in normal or "hmac" in normal:
        return "authentication_failed"
    return "provider_rejected"


async def _api_call(credentials: PayoutCredentials, command: Command, fields: dict[str, str] | None = None) -> object:
    data = {"version": "1", "cmd": command, "key": credentials.public_key, "format": "json", **(fields or {})}
    body = urlencode(data).encode("ascii")
    signature = hmac.digest(credentials.private_key.encode(), body, "sha512").hex()
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(12, connect=5), follow_redirects=False, trust_env=False) as client:
            response = await client.post(API_URL, content=body, headers={
                "Content-Type": "application/x-www-form-urlencoded", "HMAC": signature,
            })
            response.raise_for_status()
            if len(response.content) > MAX_RESPONSE_BYTES:
                raise ValueError("oversized response")
            payload = response.json(parse_float=Decimal)
    except (httpx.HTTPError, ValueError, RecursionError):
        raise ProviderUnavailable("payment provider response unavailable") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("error"), str):
        raise ProviderUnavailable("payment provider response unavailable")
    if payload["error"] != "ok":
        raise ProviderRejected(_rejection_code(payload["error"]))
    if "result" not in payload:
        raise ProviderUnavailable("payment provider response unavailable")
    return payload["result"]


async def fetch_basic_info(credentials: PayoutCredentials) -> str:
    result = await _api_call(credentials, "get_basic_info")
    merchant = result.get("merchant_id") if isinstance(result, dict) else None
    if not isinstance(merchant, str) or not re.fullmatch(r"[a-fA-F0-9]{32}", merchant):
        raise ProviderUnavailable("payment provider account unavailable")
    return merchant.lower()


async def fetch_balances(credentials: PayoutCredentials) -> dict[str, int]:
    result = await _api_call(credentials, "balances", {"all": "1"})
    if not isinstance(result, dict):
        raise ProviderUnavailable("payment provider balances unavailable")
    try:
        return {
            currency: _integer(balance["balance"])
            for currency, balance in result.items()
            if isinstance(currency, str) and CURRENCY_PATTERN.fullmatch(currency)
            and isinstance(balance, dict)
        }
    except (KeyError, ValueError):
        raise ProviderUnavailable("payment provider balances unavailable") from None


async def fetch_rates(credentials: PayoutCredentials) -> dict[str, CoinRate]:
    result = await _api_call(credentials, "rates", {"accepted": "0"})
    if not isinstance(result, dict):
        raise ProviderUnavailable("payment provider rates unavailable")
    rates = {}
    try:
        for currency, details in result.items():
            if not isinstance(currency, str) or not CURRENCY_PATTERN.fullmatch(currency) or not isinstance(details, dict):
                continue
            capabilities = details.get("capabilities", [])
            if not isinstance(capabilities, list) or not all(isinstance(item, str) for item in capabilities):
                raise ValueError("invalid rate capabilities")
            name = details.get("name", currency)
            if not isinstance(name, str) or not name or len(name) > 160:
                raise ValueError("invalid currency name")
            rates[currency] = CoinRate(
                currency, name, _decimal(details["rate_btc"]),
                int((_decimal(details["tx_fee"]) * UNITS_PER_COIN).to_integral_value(rounding=ROUND_UP)), _integer(details["last_update"]),
                _integer(details["is_fiat"], maximum=1) == 1, str(details.get("status", "")),
                "wallet" in capabilities, "dest_tag" in capabilities,
            )
    except (KeyError, ValueError):
        raise ProviderUnavailable("payment provider rates unavailable") from None
    return rates


def _withdrawal_info(result: object, provider_id: str) -> WithdrawalInfo:
    if not isinstance(result, dict):
        raise ValueError("invalid withdrawal result")
    status = result.get("status")
    if type(status) is not int or status not in {-1, 0, 1, 2}:
        raise ValueError("invalid withdrawal status")
    currency = result.get("coin")
    if not isinstance(currency, str) or not CURRENCY_PATTERN.fullmatch(currency):
        raise ValueError("invalid withdrawal currency")
    units = _integer(result.get("amount"), minimum=1)
    if "amountf" in result and decimal_units(result["amountf"]) != units:
        raise ValueError("withdrawal amount mismatch")
    address, tag, txid, note = (result.get(key) for key in ("send_address", "send_dest_tag", "send_txid", "note"))
    for value, maximum in ((address, 250), (tag, 128), (txid, 250), (note, 250)):
        if value is not None and (not isinstance(value, str) or len(value) > maximum or any(ord(char) < 32 for char in value)):
            raise ValueError("invalid withdrawal metadata")
    if status == 2 and (not address or not txid):
        raise ValueError("completed withdrawal has no destination or transaction")
    created = _integer(result["time_created"]) if "time_created" in result else None
    return WithdrawalInfo(provider_id, status, currency, units, address, tag, txid, note, created)


async def fetch_withdrawal_info(credentials: PayoutCredentials, provider_id: str) -> WithdrawalInfo:
    if not PROVIDER_ID_PATTERN.fullmatch(provider_id):
        raise ValueError("invalid provider withdrawal ID")
    result = await _api_call(credentials, "get_withdrawal_info", {"id": provider_id})
    try:
        return _withdrawal_info(result, provider_id)
    except ValueError:
        raise ProviderUnavailable("payment provider withdrawal unavailable") from None


async def fetch_withdrawal_history(
    credentials: PayoutCredentials, *, newer: int = 0, limit: int = 100, start: int = 0,
) -> list[WithdrawalInfo]:
    if type(newer) is not int or newer < 0 or type(start) is not int or start < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid history pagination")
    result = await _api_call(credentials, "get_withdrawal_history", {"newer": str(newer), "limit": str(limit), "start": str(start)})
    if not isinstance(result, list) or len(result) > limit:
        raise ProviderUnavailable("payment provider history unavailable")
    try:
        rows = []
        for item in result:
            provider_id = item.get("id") if isinstance(item, dict) else None
            if not isinstance(provider_id, str) or not PROVIDER_ID_PATTERN.fullmatch(provider_id):
                raise ValueError("invalid provider withdrawal ID")
            rows.append(_withdrawal_info(item, provider_id))
        return rows
    except ValueError:
        raise ProviderUnavailable("payment provider history unavailable") from None


async def create_withdrawal(
    credentials: PayoutCredentials, *, currency: str, address: str, coin_amount: str,
    withdrawal_id: str, ipn_url: str, destination_tag: str | None = None,
) -> SubmittedWithdrawal:
    if not CURRENCY_PATTERN.fullmatch(currency) or not re.fullmatch(r"[a-zA-Z0-9-]{1,64}", withdrawal_id):
        raise ValueError("invalid payout identity")
    for value, maximum in ((address, 250), (destination_tag, 128)):
        if value is not None and (not isinstance(value, str) or not value.strip() or len(value) > maximum or any(char.isspace() or ord(char) < 32 for char in value)):
            raise ValueError("invalid payout destination")
    if not address:
        raise ValueError("invalid payout destination")
    amount_units = decimal_units(coin_amount)
    if amount_units <= 0:
        raise ValueError("invalid payout amount")
    try:
        callback = urlsplit(ipn_url)
        if (callback.scheme != "https" or not callback.hostname or callback.username is not None
            or callback.password is not None or callback.port not in {None, 443} or callback.query or callback.fragment
            or callback.path != "/api/withdrawals/coinpayments/ipn"):
            raise ValueError("invalid payout callback")
    except ValueError:
        raise ValueError("invalid payout callback") from None
    fields = {
        "amount": format_coin_amount(amount_units), "currency": currency, "address": address,
        "auto_confirm": "1", "add_tx_fee": "0", "note": "snickz-withdrawal:" + withdrawal_id,
        "ipn_url": ipn_url,
    }
    if destination_tag is not None:
        fields["dest_tag"] = destination_tag
    result = await _api_call(credentials, "create_withdrawal", fields)
    try:
        if not isinstance(result, dict) or not isinstance(result.get("id"), str) or not PROVIDER_ID_PATTERN.fullmatch(result["id"]):
            raise ValueError("invalid provider withdrawal ID")
        status = result.get("status")
        if type(status) is not int or status not in {0, 1}:
            raise ValueError("invalid created withdrawal status")
        returned_units = decimal_units(result.get("amount"))
        if not 0 < returned_units <= amount_units:
            raise ValueError("invalid created withdrawal amount")
        return SubmittedWithdrawal(result["id"], status, returned_units)
    except ValueError:
        raise ProviderUnavailable("payment provider withdrawal outcome unavailable") from None
