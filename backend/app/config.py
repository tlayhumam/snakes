from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    database_url: str = "mysql+asyncmy://snakes:snakes@127.0.0.1:3307/snakes?charset=utf8mb4"
    frontend_origin: str = "http://localhost:5173"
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


def configured_min_round_players(value: object) -> int:
    minimum = value.get("min_round_players") if isinstance(value, dict) else None
    return minimum if type(minimum) is int and 2 <= minimum <= 30 else 5


@lru_cache
def get_settings() -> Settings:
    return Settings()
