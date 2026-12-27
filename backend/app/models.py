from __future__ import annotations

import uuid
from datetime import datetime
from secrets import token_hex
from typing import Any

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def uid() -> str:
    return str(uuid.uuid4())


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    email: Mapped[str | None] = mapped_column(String(254), unique=True, index=True, nullable=True)
    phone: Mapped[str | None] = mapped_column(String(16), unique=True, index=True, nullable=True)
    snk_id: Mapped[str] = mapped_column(String(28), unique=True, index=True, default=lambda: f"SNK-{token_hex(12).upper()}")
    password_hash: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(60))
    role: Mapped[str] = mapped_column(String(20), default="player")
    referral_code: Mapped[str] = mapped_column(String(24), unique=True, index=True)
    referred_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    referral_activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    has_funded: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    wallet: Mapped["Wallet"] = relationship(back_populates="user", uselist=False)


class Session(Base):
    __tablename__ = "sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Wallet(Base):
    __tablename__ = "wallets"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    balance_micros: Mapped[int] = mapped_column(BigInteger, default=0)
    # Cash and deposited money remain withdrawable; promotional credit is play-only.
    bonus_balance_micros: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    hosted_deposit_micros: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    locked_micros: Mapped[int] = mapped_column(BigInteger, default=0)
    tickets_1: Mapped[int] = mapped_column(Integer, default=3)
    tickets_10: Mapped[int] = mapped_column(Integer, default=0)
    tickets_100: Mapped[int] = mapped_column(Integer, default=0)
    spins: Mapped[int] = mapped_column(Integer, default=3)
    store_vouchers: Mapped[int] = mapped_column(Integer, default=0)
    permanent_score_micros: Mapped[int] = mapped_column(BigInteger, default=0)
    snk_coin_micros: Mapped[int] = mapped_column(BigInteger, default=0)
    magnets: Mapped[int] = mapped_column(Integer, default=0)
    speed_boosts: Mapped[int] = mapped_column(Integer, default=0)
    cameras: Mapped[int] = mapped_column(Integer, default=0)
    premium_spins: Mapped[int] = mapped_column(Integer, default=0)
    version: Mapped[int] = mapped_column(Integer, default=1)
    user: Mapped[User] = relationship(back_populates="wallet")


class LedgerEntry(Base):
    __tablename__ = "ledger_entries"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)
    mode: Mapped[str] = mapped_column(String(12), default="demo", server_default="demo", index=True)
    amount_micros: Mapped[int] = mapped_column(BigInteger, default=0)
    # Signed promotional component of amount_micros; the remainder is cash.
    bonus_amount_micros: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    idempotency_key: Mapped[str] = mapped_column(String(96), unique=True)
    round_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class SnakeProfile(Base):
    __tablename__ = "snake_profiles"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    primary_color: Mapped[str] = mapped_column(String(12), default="#ffc238")
    secondary_color: Mapped[str] = mapped_column(String(12), default="#fff4d1")
    pattern: Mapped[str] = mapped_column(String(20), default="dots")
    design: Mapped[dict[str, str] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    sensitivity: Mapped[int] = mapped_column(Integer, default=62)
    sound: Mapped[bool] = mapped_column(Boolean, default=True)
    music: Mapped[bool] = mapped_column(Boolean, default=False)
    vibration: Mapped[bool] = mapped_column(Boolean, default=True)


class Tier(Base):
    __tablename__ = "tiers"
    cents: Mapped[int] = mapped_column(Integer, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    label_ar: Mapped[str] = mapped_column(String(80))


class Round(Base):
    __tablename__ = "rounds"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    tier_cents: Mapped[int] = mapped_column(Integer, index=True)
    state: Mapped[str] = mapped_column(String(20), default="waiting", index=True)
    mode: Mapped[str] = mapped_column(String(12), default="demo", server_default="demo", index=True)
    # New rounds pay cash stars. The database default keeps historical and
    # older application rows on their original source-preserving policy.
    cash_star_rewards: Mapped[bool] = mapped_column(Boolean, default=True, server_default="0")
    duration_seconds: Mapped[int] = mapped_column(Integer, default=300)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Participant(Base):
    __tablename__ = "participants"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    round_id: Mapped[str] = mapped_column(ForeignKey("rounds.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    display_name: Mapped[str] = mapped_column(String(60))
    is_bot: Mapped[bool] = mapped_column(Boolean, default=False)
    entry_source: Mapped[str] = mapped_column(String(20), default="cash")
    bounty_micros: Mapped[int] = mapped_column(BigInteger)
    bonus_bounty_micros: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    platform_micros: Mapped[int] = mapped_column(BigInteger)
    bonus_platform_micros: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    state: Mapped[str] = mapped_column(String(20), default="alive")
    kills: Mapped[int] = mapped_column(Integer, default=0)
    earnings_micros: Mapped[int] = mapped_column(BigInteger, default=0)
    bonus_earnings_micros: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    round_score_micros: Mapped[int] = mapped_column(BigInteger, default=0)
    bonus_round_score_micros: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    collected_stars: Mapped[int] = mapped_column(Integer, default=0)
    collected_snk_coins: Mapped[int] = mapped_column(Integer, default=0)
    __table_args__ = (UniqueConstraint("round_id", "user_id", name="uq_round_user"),)


class Kill(Base):
    __tablename__ = "kills"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    round_id: Mapped[str] = mapped_column(ForeignKey("rounds.id"), index=True)
    killer_participant_id: Mapped[str | None] = mapped_column(ForeignKey("participants.id"), nullable=True)
    victim_participant_id: Mapped[str] = mapped_column(ForeignKey("participants.id"), unique=True)
    bounty_micros: Mapped[int] = mapped_column(BigInteger)
    bonus_bounty_micros: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Deposit(Base):
    __tablename__ = "deposits"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    amount_micros: Mapped[int] = mapped_column(BigInteger)
    method: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20), default="completed")
    mode: Mapped[str] = mapped_column(String(12), default="demo", server_default="demo")
    request_key: Mapped[str | None] = mapped_column(String(36), nullable=True)
    provider_invoice_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    checkout_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        UniqueConstraint("user_id", "method", "request_key", name="uq_deposit_request"),
        UniqueConstraint("provider_invoice_id", name="uq_deposit_provider_invoice"),
    )


class WithdrawalQuote(Base):
    __tablename__ = "withdrawal_quotes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    amount_micros: Mapped[int] = mapped_column(BigInteger)
    fee_micros: Mapped[int] = mapped_column(BigInteger)
    payout_currency: Mapped[str] = mapped_column(String(24))
    payout_address: Mapped[str] = mapped_column(String(250))
    payout_tag: Mapped[str | None] = mapped_column(String(128), nullable=True)
    payout_amount_units: Mapped[int] = mapped_column(BigInteger)
    payout_fee_units: Mapped[int] = mapped_column(BigInteger)
    payout_rate_usd: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Withdrawal(Base):
    __tablename__ = "withdrawals"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    amount_micros: Mapped[int] = mapped_column(BigInteger)
    fee_micros: Mapped[int] = mapped_column(BigInteger, default=0)
    method: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    mode: Mapped[str] = mapped_column(String(12), default="demo", server_default="demo", index=True)
    destination: Mapped[str | None] = mapped_column(String(250), nullable=True)
    request_key: Mapped[str | None] = mapped_column(String(36), nullable=True)
    payout_reference: Mapped[str | None] = mapped_column(String(250), nullable=True)
    automation: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    quote_id: Mapped[str | None] = mapped_column(ForeignKey("withdrawal_quotes.id", name="fk_withdrawals_quote"), nullable=True)
    payout_currency: Mapped[str | None] = mapped_column(String(24), nullable=True)
    payout_address: Mapped[str | None] = mapped_column(String(250), nullable=True)
    payout_tag: Mapped[str | None] = mapped_column(String(128), nullable=True)
    payout_amount_units: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    payout_fee_units: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    payout_rate_usd: Mapped[str | None] = mapped_column(String(64), nullable=True)
    provider_withdrawal_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    provider_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    provider_error: Mapped[str | None] = mapped_column(String(160), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        UniqueConstraint("user_id", "request_key", name="uq_withdrawal_request"),
        UniqueConstraint("quote_id", name="uq_withdrawal_quote"),
        UniqueConstraint("provider_withdrawal_id", name="uq_withdrawal_provider"),
        Index("ix_withdrawals_automation_status", "automation", "status"),
    )


class ReferralReward(Base):
    __tablename__ = "referral_rewards"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    referrer_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    referred_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(30))
    milestone_key: Mapped[str | None] = mapped_column(String(96), nullable=True, unique=True)
    amount_micros: Mapped[int] = mapped_column(BigInteger, default=0)
    source_kill_id: Mapped[str | None] = mapped_column(ForeignKey("kills.id"), nullable=True, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RouletteReward(Base):
    __tablename__ = "roulette_rewards"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    reward_type: Mapped[str] = mapped_column(String(30))
    reward_value: Mapped[int] = mapped_column(BigInteger)
    cost_micros: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ShopPurchase(Base):
    __tablename__ = "shop_purchases"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    item_code: Mapped[str] = mapped_column(String(30), index=True)
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    cost_micros: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class VsChallenge(Base):
    __tablename__ = "vs_challenges"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    creator_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    creator_platform_id: Mapped[str] = mapped_column(String(80), index=True)
    title: Mapped[str] = mapped_column(String(120))
    reward_micros: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)
    invite_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    participants_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class VsChallengeEntry(Base):
    __tablename__ = "vs_challenge_entries"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    challenge_id: Mapped[str] = mapped_column(ForeignKey("vs_challenges.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    platform_id: Mapped[str] = mapped_column(String(80))
    state: Mapped[str] = mapped_column(String(20), default="accepted")
    score_micros: Mapped[int] = mapped_column(BigInteger, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (UniqueConstraint("challenge_id", "user_id", name="uq_vs_challenge_user"),)


class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    actor_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(80), index=True)
    target_type: Mapped[str] = mapped_column(String(40))
    target_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class VoiceReport(Base):
    __tablename__ = "voice_reports"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    # A waiting room has no persisted Round until entries are reserved.
    round_id: Mapped[str] = mapped_column(String(36), index=True)
    reporter_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    target_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    target_participant_id: Mapped[str] = mapped_column(String(36))
    reason: Mapped[str] = mapped_column(String(20))
    details: Mapped[str] = mapped_column(String(500), default="")
    status: Mapped[str] = mapped_column(String(12), default="open", index=True)
    resolved_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    __table_args__ = (UniqueConstraint("round_id", "reporter_id", "target_id", name="uq_voice_report_match_pair"),)


class VoiceBan(Base):
    __tablename__ = "voice_bans"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    banned: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", index=True)
    reason: Mapped[str] = mapped_column(String(200), default="")
    updated_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


Index("idx_participants_round_state", Participant.round_id, Participant.state)
Index("idx_withdrawals_user_status", Withdrawal.user_id, Withdrawal.status)
