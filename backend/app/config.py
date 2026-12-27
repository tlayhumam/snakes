from functools import lru_cache
from typing import Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True, hide_input_in_errors=True)

    database_url: str = "mysql+asyncmy://snakes:snakes@127.0.0.1:3307/snakes?charset=utf8mb4"
    frontend_origin: str = "http://localhost:5173"
    admin_origin: str | None = None
    turnstile_site_key: str | None = None
    turnstile_secret_key: SecretStr | None = None
    session_cookie_secure: bool = False
    session_ttl_hours: int = 168
    round_duration_seconds: int = 300
    matchmaking_seconds: int = 10
    bot_fill_enabled: bool = False
    round_capacity: int = Field(default=30, ge=2, le=30)
    vs_challenges_enabled: bool = False
    live_payments_enabled: bool = False
    coinpayments_api_origin: str | None = None
    coinpayments_client_id: str | None = None
    coinpayments_client_secret: SecretStr | None = None
    coinpayments_usd_currency_id: str | None = None
    coinpayments_webhook_url: str | None = None
    coinpayments_merchant_id: str | None = None
    coinpayments_ipn_secret: SecretStr | None = None
    coinpayments_public_key: str | None = None
    coinpayments_private_key: SecretStr | None = None
    auto_withdrawals_enabled: bool = False
    voice_enabled: bool = False
    livekit_url: str | None = None
    livekit_api_url: str | None = None
    livekit_api_key: str | None = None
    livekit_api_secret: SecretStr | None = None
    voice_turn_url: str | None = None
    voice_turn_secret: SecretStr | None = None

    @model_validator(mode="after")
    def validate_voice_config(self) -> Self:
        if self.voice_enabled:
            if not all((self.livekit_url, self.livekit_api_url, self.livekit_api_key, self.livekit_api_secret)):
                raise ValueError("Voice requires LIVEKIT_URL, LIVEKIT_API_URL, LIVEKIT_API_KEY and LIVEKIT_API_SECRET")
            public = urlsplit(self.livekit_url)
            internal = urlsplit(self.livekit_api_url)
            if public.scheme not in {"wss", "ws"} or not public.hostname or public.username or public.password or public.query or public.fragment:
                raise ValueError("LIVEKIT_URL must be a WebSocket URL without credentials or query parameters")
            if internal.scheme not in {"https", "http"} or not internal.hostname or internal.username or internal.password or internal.query or internal.fragment:
                raise ValueError("LIVEKIT_API_URL must be an HTTP URL without credentials or query parameters")
            if self.session_cookie_secure and public.scheme != "wss":
                raise ValueError("Production voice requires WSS")
            if len(self.livekit_api_secret.get_secret_value()) < 32:
                raise ValueError("LIVEKIT_API_SECRET must contain at least 32 characters")
        if bool(self.voice_turn_url) != bool(self.voice_turn_secret):
            raise ValueError("Set both VOICE_TURN_URL and VOICE_TURN_SECRET")
        if self.voice_turn_url and (not self.voice_turn_url.startswith(("turn:", "turns:")) or any(c.isspace() for c in self.voice_turn_url)):
            raise ValueError("VOICE_TURN_URL must be a TURN URL")
        return self

    @field_validator("admin_origin")
    @classmethod
    def validate_admin_origin(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if any(char.isspace() or ord(char) < 33 for char in value):
            raise ValueError("ADMIN_ORIGIN must be an HTTPS origin")
        parsed = urlsplit(value)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or ":" in parsed.hostname
            or parsed.path not in {"", "/"} or parsed.query or parsed.fragment or parsed.port not in {None, 443}):
            raise ValueError("ADMIN_ORIGIN must be an HTTPS origin")
        return f"https://{parsed.hostname.lower()}"

    @model_validator(mode="after")
    def validate_turnstile_keys(self) -> Self:
        site_key = self.turnstile_site_key
        secret_key = self.turnstile_secret_key
        if site_key is None and secret_key is None:
            return self
        if not site_key or not site_key.strip() or secret_key is None or not secret_key.get_secret_value().strip():
            raise ValueError("Set both TURNSTILE_SITE_KEY and TURNSTILE_SECRET_KEY to enable signup verification")
        if not urlsplit(self.frontend_origin).hostname:
            raise ValueError("FRONTEND_ORIGIN must include a hostname when Turnstile is enabled")
        return self


def configured_min_round_players(value: object) -> int:
    minimum = value.get("min_round_players") if isinstance(value, dict) else None
    return minimum if type(minimum) is int and 2 <= minimum <= 30 else 5


def configured_bot_fill(value: object) -> bool:
    """The pilot is opt-in; malformed persisted values fail closed."""
    if isinstance(value, dict) and "bot_fill_enabled" in value:
        return value["bot_fill_enabled"] is True
    return get_settings().bot_fill_enabled


@lru_cache
def get_settings() -> Settings:
    return Settings()
