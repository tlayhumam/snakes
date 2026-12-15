from functools import lru_cache
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    database_url: str = "mysql+asyncmy://snakes:snakes@127.0.0.1:3307/snakes?charset=utf8mb4"
    frontend_origin: str = "http://localhost:5173"
    admin_origin: str | None = None
    session_cookie_secure: bool = False
    session_ttl_hours: int = 168
    round_duration_seconds: int = 300
    matchmaking_seconds: int = 10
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


def configured_min_round_players(value: object) -> int:
    minimum = value.get("min_round_players") if isinstance(value, dict) else None
    return minimum if type(minimum) is int and 2 <= minimum <= 30 else 5


@lru_cache
def get_settings() -> Settings:
    return Settings()
