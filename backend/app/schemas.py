import re
from typing import Annotated, Literal
from unicodedata import decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, TypeAdapter, field_validator, model_validator


email_identifier = TypeAdapter(EmailStr)


def normalize_phone(value: str) -> str:
    if len(value) > 40:
        raise ValueError("أدخل رقم هاتف دولياً صالحاً")
    number = "".join(str(decimal(char)) if char.isdecimal() else char for char in value)
    number = re.sub(r"[\s().-]", "", number)
    if number.startswith("00"):
        number = "+" + number[2:]
    if not re.fullmatch(r"\+[1-9][0-9]{7,14}", number):
        raise ValueError("أدخل رقم الهاتف مع رمز الدولة، مثل +963")
    return number


class ContactInput(BaseModel):
    email: EmailStr | None = None
    phone: str | None = None

    @field_validator("email")
    @classmethod
    def normalize_email_field(cls, value: str | None) -> str | None:
        return value.lower() if value is not None else None

    @field_validator("phone")
    @classmethod
    def normalize_phone_field(cls, value: str | None) -> str | None:
        return normalize_phone(value) if value is not None else None


class RegisterInput(ContactInput):
    password: str = Field(min_length=8, max_length=128)
    display_name: str | None = Field(default=None, min_length=2, max_length=60)
    referral_code: str | None = Field(default=None, max_length=24)
    turnstile_token: str | None = Field(default=None, max_length=2048, repr=False)

    @field_validator("display_name", mode="before")
    @classmethod
    def normalize_display_name(cls, value: object) -> object:
        return " ".join(value.split()) if isinstance(value, str) else value

    @model_validator(mode="after")
    def validate_registration_identity(self):
        if (self.email is None) == (self.phone is None):
            raise ValueError("أدخل بريداً إلكترونياً أو رقم هاتف واحداً")
        if self.phone is not None and self.display_name is None:
            raise ValueError("أدخل اسمك الكامل")
        return self


class LoginInput(ContactInput):
    identifier: str | None = Field(default=None, max_length=254)
    password: str = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def validate_login_identity(self):
        if sum(value is not None for value in (self.email, self.phone, self.identifier)) != 1:
            raise ValueError("أدخل بريدك الإلكتروني أو رقم هاتفك")
        if self.identifier is not None:
            identifier = self.identifier.strip()
            if "@" in identifier:
                self.email = email_identifier.validate_python(identifier).lower()
            else:
                self.phone = normalize_phone(identifier)
        return self


class DepositInput(BaseModel):
    amount_cents: int = Field(ge=1000, le=1_000_000)
    method: Literal["shamcash", "coinpayments", "agent"]


class WithdrawalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount_cents: int = Field(strict=True, ge=500, le=1_000_000)
    method: Literal["shamcash", "coinpayments", "agent"]
    destination: str | None = Field(default=None, min_length=3, max_length=250)
    idempotency_key: UUID | None = None
    quote_id: UUID | None = None

    @field_validator("destination")
    @classmethod
    def normalize_destination(cls, value: str | None) -> str | None:
        if value is not None and (len(value.strip()) < 3 or any(ord(char) < 32 for char in value)):
            raise ValueError("أدخل بيانات وجهة السحب بشكل صحيح")
        return value.strip() if value is not None else None


class WithdrawalQuoteInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount_cents: int = Field(strict=True, ge=500, le=1_000_000)
    currency: str = Field(min_length=2, max_length=24)
    address: str = Field(min_length=3, max_length=250)
    destination_tag: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        value = value.strip().upper()
        if not re.fullmatch(r"[A-Z0-9._-]{2,24}", value):
            raise ValueError("اختر عملة السحب من القائمة")
        return value

    @field_validator("address")
    @classmethod
    def normalize_address(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 3 or any(char.isspace() or ord(char) < 32 for char in value):
            raise ValueError("أدخل عنوان المحفظة بشكل صحيح")
        return value

    @field_validator("destination_tag")
    @classmethod
    def normalize_tag(cls, value: str | None) -> str | None:
        if value is not None:
            value = value.strip()
            if not value or any(char.isspace() or ord(char) < 32 for char in value):
                raise ValueError("أدخل رمز وجهة السحب بشكل صحيح")
        return value


class SnakeFlag(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["flag"]
    country: Literal["SY", "IQ", "PS", "JO", "LB", "SA", "AE", "EG", "TR", "DZ", "MA", "TN"]


DRAWING_HEX_LENGTH = 24 * 12 * 6


class SnakeDrawing(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["drawing"]
    pixels: str = Field(min_length=DRAWING_HEX_LENGTH, max_length=DRAWING_HEX_LENGTH, pattern=r"^[0-9a-fA-F]+$")

    @field_validator("pixels")
    @classmethod
    def normalize_pixels(cls, value: str) -> str:
        return value.lower()


SnakeDesign = Annotated[SnakeFlag | SnakeDrawing, Field(discriminator="kind")]


class SnakeInput(BaseModel):
    primary: str = "#ffc238"
    secondary: str = "#fff4d1"
    pattern: Literal["dots", "bands", "stars"] = "dots"
    design: SnakeDesign | None = None

    @field_validator("primary", "secondary")
    @classmethod
    def validate_color(cls, value: str) -> str:
        if len(value) != 7 or not value.startswith("#"):
            raise ValueError("invalid color")
        int(value[1:], 16)
        return value.lower()


class SettingsInput(BaseModel):
    sound: bool = True
    music: bool = False
    vibration: bool = True
    sensitivity: int = Field(default=62, ge=1, le=100)


RoundPlayerMinimum = Annotated[int, Field(strict=True, ge=2, le=30)]


class MatchmakingConfigInput(BaseModel):
    min_round_players: RoundPlayerMinimum
    bot_fill_enabled: bool | None = Field(default=None, strict=True)


class AdminConfigInput(BaseModel):
    round_duration_seconds: int = Field(ge=60, le=1800)
    min_deposit_cents: int = Field(ge=100)
    min_withdrawal_cents: int = Field(ge=100)
    withdrawal_fee_bps: int = Field(ge=0, le=3000)
    shamcash_enabled: bool
    coinpayments_enabled: bool
    agent_enabled: bool
    min_round_players: RoundPlayerMinimum | None = None
    bot_fill_enabled: bool | None = Field(default=None, strict=True)


class WithdrawalDecision(BaseModel):
    decision: Literal["approved", "rejected"]
    payout_reference: str | None = Field(default=None, min_length=3, max_length=250)

    @field_validator("payout_reference")
    @classmethod
    def normalize_payout_reference(cls, value: str | None) -> str | None:
        if value is not None and (len(value.strip()) < 3 or any(ord(char) < 32 for char in value)):
            raise ValueError("أدخل مرجع التحويل بشكل صحيح")
        return value.strip() if value is not None else None


class ShopPurchaseInput(BaseModel):
    item_code: Literal["magnet", "speed", "camera", "premium_spin"]
    quantity: int = Field(default=1, ge=1, le=10)


class VsChallengeInput(BaseModel):
    title: str = Field(min_length=3, max_length=120)
    creator_platform_id: str = Field(min_length=2, max_length=80)
    reward_cents: int = Field(ge=100, le=1_000_000)
    invite_enabled: bool = True


class VsChallengeJoinInput(BaseModel):
    platform_id: str = Field(min_length=2, max_length=80)
