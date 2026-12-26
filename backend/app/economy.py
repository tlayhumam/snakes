import random
import string
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import get_settings
from .domain import EntrySplit, MICROS_PER_CENT
from .models import (
    AppSetting, AuditEvent, Deposit, Kill, LedgerEntry, Participant, ReferralReward, Round,
    RouletteReward, ShopPurchase, Tier, User, Wallet, Withdrawal, WithdrawalQuote,
)


BOT_TIER_CENTS = 1
BOT_BOUNTY_MICROS = EntrySplit.for_tier(BOT_TIER_CENTS).bounty_micros
BOT_ENTRY_SOURCE = "bot"
BOT_FUNDING_KIND = "bot_bounty_funding"
BOT_FUNDING_KEY = "bot-bounty:"


def make_referral_code() -> str:
    return "SNK-" + "".join(random.choices(string.ascii_uppercase + string.digits, k=8))


async def locked_wallet(db: AsyncSession, user_id: str) -> Wallet:
    wallet = (await db.execute(select(Wallet).where(Wallet.user_id == user_id).with_for_update())).scalar_one_or_none()
    if not wallet:
        raise HTTPException(404, "المحفظة غير موجودة")
    return wallet


def wallet_mode() -> str:
    return "live" if get_settings().live_payments_enabled else "demo"


def add_ledger(
    db: AsyncSession, *, user_id: str | None, kind: str, amount_micros: int, key: str,
    bonus_amount_micros: int = 0, round_id: str | None = None, details: dict | None = None, mode: str | None = None,
) -> None:
    if not min(0, amount_micros) <= bonus_amount_micros <= max(0, amount_micros):
        raise ValueError(f"Ledger bonus amount does not match the total for {kind}")
    if amount_micros == 0:
        return
    db.add(LedgerEntry(
        user_id=user_id, kind=kind, mode=mode or wallet_mode(), amount_micros=amount_micros,
        bonus_amount_micros=bonus_amount_micros, idempotency_key=key, round_id=round_id, details=details,
    ))


def spend_play_funds(wallet: Wallet, amount_micros: int) -> int:
    """Spend promotional play credit first and return the promotional component."""
    if amount_micros < 0:
        raise ValueError("Play cost cannot be negative")
    bonus_spent = min(wallet.bonus_balance_micros, amount_micros)
    cash_spent = amount_micros - bonus_spent
    if wallet.balance_micros < cash_spent:
        raise HTTPException(409, "الرصيد غير كافٍ")
    wallet.balance_micros -= cash_spent
    wallet.bonus_balance_micros -= bonus_spent
    return bonus_spent


async def round_pays_cash_stars(db: AsyncSession, round_id: str) -> bool:
    cash_stars = await db.scalar(select(Round.cash_star_rewards).where(Round.id == round_id))
    if cash_stars is None:
        raise RuntimeError(f"Unknown round {round_id}")
    return cash_stars


async def activate_funded_account(db: AsyncSession, user: User, amount_micros: int) -> bool:
    """Activate access and the referral milestone once after a confirmed funding credit."""
    if amount_micros < 1_000 * MICROS_PER_CENT:
        return False
    fresh = (await db.execute(
        select(User).where(User.id == user.id).with_for_update().execution_options(populate_existing=True)
    )).scalar_one()
    if fresh.has_funded:
        return False
    fresh.has_funded = True
    if fresh.referred_by_id and not fresh.referral_activated_at:
        ref_wallet = await locked_wallet(db, fresh.referred_by_id)
        ref_wallet.tickets_10 += 5
        ref_wallet.spins += 5
        fresh.referral_activated_at = datetime.now(timezone.utc)
        db.add(ReferralReward(
            referrer_id=fresh.referred_by_id, referred_id=fresh.id, kind="activation",
            milestone_key=f"activation:{fresh.id}",
        ))
    return True


async def demo_deposit(db: AsyncSession, user: User, amount_cents: int, method: str) -> Deposit:
    if amount_cents < 1000:
        raise HTTPException(422, "الحد الأدنى للإيداع $10")
    wallet = await locked_wallet(db, user.id); micros = amount_cents * MICROS_PER_CENT
    deposit = Deposit(user_id=user.id, amount_micros=micros, method=method, status="completed")
    db.add(deposit); await db.flush(); wallet.balance_micros += micros
    add_ledger(db, user_id=user.id, kind="demo_deposit", amount_micros=micros, key=f"deposit:{deposit.id}", details={"method": method})
    await activate_funded_account(db, user, micros)
    return deposit


async def create_withdrawal(
    db: AsyncSession, user: User, amount_cents: int, method: str,
    *, destination: str | None = None, request_key: str | None = None, quote_id: str | None = None,
) -> Withdrawal:
    mode = wallet_mode()
    automatic = mode == "live" and getattr(get_settings(), "auto_withdrawals_enabled", False)
    if method not in {"coinpayments", "shamcash", "agent"}:
        raise HTTPException(422, "وسيلة السحب غير متاحة")
    if type(amount_cents) is not int or not 500 <= amount_cents <= 1_000_000:
        raise HTTPException(422, "أدخل مبلغ سحب صالحاً يبدأ من $5")
    if request_key is not None:
        try:
            request_key = str(UUID(request_key))
        except (ValueError, TypeError, AttributeError):
            raise HTTPException(422, "معرّف طلب السحب غير صالح") from None
    if quote_id is not None:
        try:
            quote_id = str(UUID(quote_id))
        except (ValueError, TypeError, AttributeError):
            raise HTTPException(422, "عرض السحب غير صالح") from None
    destination = destination.strip() if isinstance(destination, str) else None
    if destination and any(ord(char) < 32 for char in destination):
        raise HTTPException(422, "وجهة السحب غير صالحة")
    if mode == "live" and not request_key:
        raise HTTPException(422, "أدخل معرّف طلب السحب")

    wallet = await locked_wallet(db, user.id)
    micros = amount_cents * MICROS_PER_CENT
    if request_key:
        # A current read is required after waiting for the wallet lock under
        # InnoDB REPEATABLE READ; an earlier user lookup may have opened a snapshot.
        existing = await db.scalar(select(Withdrawal).where(
            Withdrawal.user_id == user.id, Withdrawal.request_key == request_key,
        ).with_for_update())
        if existing is not None:
            same_request = (existing.amount_micros, existing.method, existing.mode) == (micros, method, mode)
            if existing.automation:
                same_request = same_request and existing.quote_id == quote_id and destination is None
            else:
                same_request = same_request and existing.destination == destination and quote_id is None
            if not same_request:
                raise HTTPException(409, "معرّف الطلب مستخدم لسحب مختلف")
            return existing
    if mode == "live" and method != "coinpayments":
        raise HTTPException(409, "وسيلة السحب غير متاحة حالياً")
    if quote_id is not None and not automatic:
        raise HTTPException(409, "السحب الآلي غير متاح حالياً")
    if automatic and (quote_id is None or destination is not None):
        raise HTTPException(422, "أكّد عرض السحب الصادر من الخادم")
    if mode == "live" and not automatic and (not destination or len(destination) < 3 or len(destination) > 250):
        raise HTTPException(422, "أدخل وجهة السحب")

    setting = await db.get(AppSetting, "core")
    core = setting.value if setting and isinstance(setting.value, dict) else {}
    configured_minimum = core.get("min_withdrawal_cents", 500)
    minimum = max(500, configured_minimum if type(configured_minimum) is int else 500)
    if amount_cents < minimum:
        raise HTTPException(422, f"الحد الأدنى للسحب ${minimum / 100:.2f}")
    if not core.get(f"{method}_enabled", True):
        raise HTTPException(409, "وسيلة السحب غير متاحة حالياً")
    configured_fee = core.get("withdrawal_fee_bps", 0)
    fee_bps = configured_fee if type(configured_fee) is int and 0 <= configured_fee <= 3000 else 0
    fee_micros = micros * fee_bps // 10_000
    quote = None
    if automatic:
        quote = await db.scalar(select(WithdrawalQuote).where(
            WithdrawalQuote.id == quote_id, WithdrawalQuote.user_id == user.id,
        ).with_for_update())
        if quote is None:
            raise HTTPException(404, "عرض السحب غير موجود")
        expires_at = quote.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            raise HTTPException(409, "انتهت صلاحية عرض السحب. اطلب عرضاً جديداً")
        if quote.amount_micros != micros:
            raise HTTPException(409, "مبلغ السحب لا يطابق العرض")
        if not (0 <= quote.fee_micros < micros and 0 < quote.payout_amount_units <= 2**63 - 1
                and 0 <= quote.payout_fee_units <= 2**63 - 1):
            raise HTTPException(409, "قيمة عرض السحب غير صالحة")
        consumed = await db.scalar(select(Withdrawal.id).where(Withdrawal.quote_id == quote.id).with_for_update())
        if consumed is not None:
            raise HTTPException(409, "استُخدم عرض السحب بالفعل")
        fee_micros = quote.fee_micros
        destination = quote.payout_address
    if wallet.balance_micros < micros:
        raise HTTPException(409, "الرصيد غير كافٍ")

    wallet.balance_micros -= micros
    wallet.locked_micros += micros
    row = Withdrawal(
        user_id=user.id, amount_micros=micros, fee_micros=fee_micros, method=method,
        status="queued" if automatic else "pending", mode=mode, destination=destination,
        request_key=request_key, automation=automatic,
    )
    if quote is not None:
        row.quote_id = quote.id
        row.payout_currency = quote.payout_currency
        row.payout_address = quote.payout_address
        row.payout_tag = quote.payout_tag
        row.payout_amount_units = quote.payout_amount_units
        row.payout_fee_units = quote.payout_fee_units
        row.payout_rate_usd = quote.payout_rate_usd
        row.updated_at = datetime.now(timezone.utc)
    db.add(row)
    await db.flush()
    await db.refresh(row)
    add_ledger(db, user_id=user.id, kind="withdrawal_hold", amount_micros=-micros, key=f"withdrawal:{row.id}", mode=mode)
    return row


async def reserve_entry(db: AsyncSession, user: User, round_id: str, tier_cents: int, *, participant_id: str | None = None) -> Participant:
    tier = await db.get(Tier, tier_cents)
    if not tier or not tier.enabled:
        raise HTTPException(404, "الفئة غير موجودة")
    if tier_cents > 1 and not user.has_funded:
        raise HTTPException(403, "أودع $10 أولاً لفتح هذه الفئة")
    cash_stars = await round_pays_cash_stars(db, round_id)
    wallet = await locked_wallet(db, user.id)
    split = EntrySplit.for_tier(tier_cents)
    ticket_field = f"tickets_{tier_cents}"
    if getattr(wallet, ticket_field, 0) > 0:
        setattr(wallet, ticket_field, getattr(wallet, ticket_field) - 1)
        source = "ticket"
        platform_micros = 0
        paid_micros = 0
        bonus_paid = 0
        bonus_platform = 0
        bonus_bounty = split.bounty_micros
    else:
        source = "cash"
        platform_micros = split.platform_micros
        paid_micros = platform_micros + split.bounty_micros
        bonus_paid = spend_play_funds(wallet, paid_micros)
        bonus_platform = bonus_paid * platform_micros // paid_micros
        bonus_bounty = bonus_paid - bonus_platform
    participant = Participant(
        id=participant_id, round_id=round_id, user_id=user.id, display_name=user.display_name, is_bot=False,
        entry_source=source, bounty_micros=split.bounty_micros, bonus_bounty_micros=bonus_bounty,
        platform_micros=platform_micros, bonus_platform_micros=bonus_platform,
    )
    db.add(participant)
    await db.flush()
    add_ledger(
        db, user_id=user.id, kind="round_entry", amount_micros=-paid_micros, key=f"entry:{participant.id}",
        bonus_amount_micros=-bonus_paid,
        round_id=round_id, details={"source": source, "tier_cents": tier_cents},
    )
    if source == "ticket":
        add_ledger(
            db, user_id=None, kind="ticket_bounty_funding" if wallet_mode() == "live" else "demo_ticket_bounty_funding", amount_micros=-split.bounty_micros,
            bonus_amount_micros=0 if cash_stars else -bonus_bounty,
            key=f"ticket-bounty:{participant.id}", round_id=round_id,
        )
    else:
        add_ledger(
            db, user_id=None, kind="platform_entry_share", amount_micros=platform_micros,
            bonus_amount_micros=bonus_platform, key=f"platform-entry:{participant.id}", round_id=round_id,
        )
        if cash_stars and bonus_bounty:
            # Retire the promotional stake allocated to prizes and replace it with cash.
            add_ledger(
                db, user_id=None, kind="cash_star_promo_funding", amount_micros=-bonus_bounty,
                key=f"cash-star-sponsor:{participant.id}", round_id=round_id,
            )
            add_ledger(
                db, user_id=None, kind="cash_star_bonus_retirement", amount_micros=bonus_bounty,
                bonus_amount_micros=bonus_bounty, key=f"cash-star-retire:{participant.id}", round_id=round_id,
            )
    return participant


async def reserve_bot_entry(
    db: AsyncSession, round_id: str, tier_cents: int, *, participant_id: str, display_name: str,
) -> Participant:
    """Reserve one sponsor-funded seat during formation of a one-cent cash-star round."""
    row = await db.get(Round, round_id, with_for_update=True)
    if not row or tier_cents != BOT_TIER_CENTS or row.tier_cents != tier_cents or not row.cash_star_rewards:
        raise RuntimeError(f"Round {round_id} is not eligible for sponsored bot seats")
    key = BOT_FUNDING_KEY + participant_id
    existing = await db.get(Participant, participant_id, with_for_update=True)
    if existing is not None:
        sponsor = await db.scalar(select(LedgerEntry).where(LedgerEntry.idempotency_key == key).with_for_update())
        if (
            existing.round_id != round_id or not existing.is_bot or existing.user_id is not None
            or existing.entry_source != BOT_ENTRY_SOURCE or existing.bounty_micros != BOT_BOUNTY_MICROS
            or not sponsor or sponsor.round_id != round_id or sponsor.kind != BOT_FUNDING_KIND
            or sponsor.user_id is not None or sponsor.mode != row.mode
            or sponsor.amount_micros != -BOT_BOUNTY_MICROS or sponsor.bonus_amount_micros != 0
        ):
            raise RuntimeError(f"Bot seat {participant_id} does not match its sponsorship")
        return existing

    human = await db.scalar(select(Participant.id).where(
        Participant.round_id == round_id, Participant.is_bot.is_(False),
        Participant.user_id.is_not(None), Participant.state == "alive",
    ).limit(1))
    if row.state not in {"waiting", "starting"} or not human:
        raise RuntimeError(f"Round {round_id} has no eligible human seat in formation")

    participant = Participant(
        id=participant_id, round_id=round_id, user_id=None, display_name=display_name,
        is_bot=True, entry_source=BOT_ENTRY_SOURCE, bounty_micros=BOT_BOUNTY_MICROS,
        platform_micros=0, bonus_bounty_micros=0, bonus_platform_micros=0,
    )
    db.add(participant)
    add_ledger(
        db, user_id=None, kind=BOT_FUNDING_KIND, amount_micros=-BOT_BOUNTY_MICROS,
        key=key, round_id=round_id, details={"participant_id": participant_id}, mode=row.mode,
    )
    await db.flush()
    return participant


async def settle_bot_outcome(
    db: AsyncSession, participant_id: str, *,
    state: Literal["cashed_out", "survived", "timed_out"], stars: int, kills: int,
) -> None:
    """Close a bot seat. Its held value remains unawarded in the round pool."""
    participant = await db.get(Participant, participant_id, with_for_update=True)
    if not participant or not participant.is_bot or participant.user_id is not None or participant.entry_source != BOT_ENTRY_SOURCE:
        raise RuntimeError(f"Participant {participant_id} is not a sponsored bot seat")
    if participant.state == state:
        return
    if participant.state != "alive":
        raise RuntimeError(f"Bot seat {participant_id} cannot close from {participant.state}")
    participant.state = state
    participant.kills = kills
    participant.collected_stars = stars
    participant.round_score_micros = 0
    participant.bonus_round_score_micros = 0
    participant.earnings_micros = 0
    participant.bonus_earnings_micros = 0


async def record_star_drop(
    db: AsyncSession, round_id: str, killer_id: str | None, victim_id: str, dropped_micros: int,
    *, bonus_dropped_micros: int = 0,
) -> Kill | None:
    """Keep eliminated snakes' value at risk in arena stars."""
    victim = (await db.execute(select(Participant).where(Participant.id == victim_id).with_for_update())).scalar_one()
    if victim.state != "alive":
        return None
    if (not 0 <= bonus_dropped_micros <= dropped_micros
            or (bonus_dropped_micros and await round_pays_cash_stars(db, round_id))):
        raise RuntimeError(f"Invalid bounty drop for participant {victim_id}")
    killer = None
    if killer_id:
        killer = (await db.execute(select(Participant).where(Participant.id == killer_id).with_for_update())).scalar_one()
    victim.state = "eliminated"
    victim.round_score_micros = 0
    victim.bonus_round_score_micros = 0
    row = Kill(
        round_id=round_id,
        killer_participant_id=killer_id,
        victim_participant_id=victim_id,
        bounty_micros=dropped_micros,
        bonus_bounty_micros=bonus_dropped_micros,
    )
    db.add(row)
    if killer:
        killer.kills += 1
    return row


async def bank_round_progress(db: AsyncSession, participant_id: str, round_score_micros: int, stars: int, snk_coins: int) -> None:
    participant = (await db.execute(select(Participant).where(Participant.id == participant_id).with_for_update())).scalar_one()
    participant.round_score_micros = round_score_micros
    participant.bonus_round_score_micros = 0
    participant.collected_stars = stars
    participant.collected_snk_coins = snk_coins
    if not participant.user_id:
        return
    wallet = await locked_wallet(db, participant.user_id)
    wallet.permanent_score_micros += round_score_micros
    wallet.snk_coin_micros += snk_coins * 30_000


async def unclaimed_round_bounty(db: AsyncSession, round_id: str) -> tuple[int, int]:
    """Return the remaining cash and promotional components of the bounty pool."""
    cash_stars = await round_pays_cash_stars(db, round_id)
    human = Participant.is_bot.is_(False)
    eligible = human
    if cash_stars:
        mode = select(Round.mode).where(Round.id == round_id, Round.tier_cents == BOT_TIER_CENTS).scalar_subquery()
        sponsored = select(LedgerEntry.id).where(
            LedgerEntry.idempotency_key == BOT_FUNDING_KEY + Participant.id,
            LedgerEntry.round_id == Participant.round_id, LedgerEntry.kind == BOT_FUNDING_KIND,
            LedgerEntry.user_id.is_(None), LedgerEntry.mode == mode,
            LedgerEntry.amount_micros == -BOT_BOUNTY_MICROS, LedgerEntry.bonus_amount_micros == 0,
        ).exists()
        eligible |= (
            Participant.is_bot.is_(True) & Participant.user_id.is_(None)
            & (Participant.entry_source == BOT_ENTRY_SOURCE) & (Participant.bounty_micros == BOT_BOUNTY_MICROS)
            & sponsored
        )
    bounty, awarded, bonus_bounty, bonus_awarded = (await db.execute(
        select(
            func.coalesce(func.sum(Participant.bounty_micros), 0),
            func.coalesce(func.sum(case((human, Participant.earnings_micros), else_=0)), 0),
            func.coalesce(func.sum(Participant.bonus_bounty_micros), 0),
            func.coalesce(func.sum(case((human, Participant.bonus_earnings_micros), else_=0)), 0),
        ).where(Participant.round_id == round_id, eligible)
    )).one()
    if cash_stars and bonus_awarded:
        raise RuntimeError(f"Cash star round {round_id} has promotional payouts")
    bonus_remaining = 0 if cash_stars else int(bonus_bounty - bonus_awarded)
    cash_remaining = int(bounty - awarded) - bonus_remaining
    if min(cash_remaining, bonus_remaining) < 0:
        raise RuntimeError(f"Bounty awards exceed reserved funds for round {round_id}")
    return cash_remaining, bonus_remaining


async def settle_round_fund(db: AsyncSession, round_id: str) -> int:
    """Record the undistributed bounty once while the caller holds the round lock."""
    key = f"round-fund:{round_id}"
    existing = await db.scalar(select(LedgerEntry).where(LedgerEntry.idempotency_key == key))
    if existing is not None:
        return existing.amount_micros
    cash_remaining, bonus_remaining = await unclaimed_round_bounty(db, round_id)
    remaining = cash_remaining + bonus_remaining
    add_ledger(
        db, user_id=None, kind="round_fund", amount_micros=remaining,
        bonus_amount_micros=bonus_remaining, key=key, round_id=round_id,
    )
    return remaining


async def settle_round_survivor(
    db: AsyncSession, participant_id: str, round_score_micros: int, stars: int, snk_coins: int, kills: int,
    *, payout: bool, bonus_round_score_micros: int = 0,
) -> int:
    participant = await db.get(Participant, participant_id, with_for_update=True)
    if not participant or not participant.user_id or participant.state not in {"alive", "survived", "timed_out"}:
        raise RuntimeError(f"Participant {participant_id} is not available for round settlement")
    if participant.state != "alive":
        return participant.earnings_micros
    if payout:
        wallet = await locked_wallet(db, participant.user_id)
        await _pay_collected_stars(
            db, participant, wallet, round_score_micros, bonus_round_score_micros, stars, snk_coins, "round_winner_payout",
        )
    else:
        await bank_round_progress(db, participant.id, 0, stars, snk_coins)
    participant.state = "survived" if payout else "timed_out"
    participant.kills = kills
    return participant.earnings_micros


async def _pay_collected_stars(
    db: AsyncSession, participant: Participant, wallet: Wallet, score: int, bonus_score: int,
    stars: int, coins: int, kind: str,
) -> None:
    cash_score = score - bonus_score
    cash_remaining, bonus_remaining = await unclaimed_round_bounty(db, participant.round_id)
    if not (0 <= cash_score <= cash_remaining and 0 <= bonus_score <= bonus_remaining):
        raise RuntimeError(f"Invalid bounty payout for participant {participant.id}")
    participant.round_score_micros = score
    participant.bonus_round_score_micros = bonus_score
    participant.earnings_micros = score
    participant.bonus_earnings_micros = bonus_score
    participant.collected_stars = stars
    participant.collected_snk_coins = coins
    wallet.balance_micros += cash_score
    wallet.bonus_balance_micros += bonus_score
    wallet.permanent_score_micros += score
    wallet.snk_coin_micros += coins * 30_000
    add_ledger(
        db, user_id=participant.user_id, kind=kind, amount_micros=score, key=f"{kind}:{participant.id}",
        bonus_amount_micros=bonus_score, round_id=participant.round_id, details={"stars": stars, "snk_coins": coins},
    )


@dataclass(frozen=True)
class CashoutReceipt:
    payout_micros: int
    earnings_micros: int
    balance_micros: int
    permanent_score_micros: int
    bonus_payout_micros: int = 0
    bonus_balance_micros: int = 0


async def settle_cashout(
    db: AsyncSession, participant_id: str, round_score_micros: int, stars: int, snk_coins: int, kills: int,
    *, bonus_round_score_micros: int = 0,
) -> CashoutReceipt:
    participant = await db.get(Participant, participant_id, with_for_update=True)
    if not participant or not participant.user_id or participant.state not in {"alive", "cashed_out"}:
        raise RuntimeError(f"Participant {participant_id} is not available for cash-out")
    wallet = await locked_wallet(db, participant.user_id)
    if participant.state == "alive":
        await _pay_collected_stars(
            db, participant, wallet, round_score_micros, bonus_round_score_micros, stars, snk_coins, "round_cashout",
        )
        participant.state = "cashed_out"
        participant.kills = kills
    return CashoutReceipt(
        payout_micros=participant.earnings_micros,
        earnings_micros=participant.earnings_micros,
        balance_micros=wallet.balance_micros,
        permanent_score_micros=wallet.permanent_score_micros,
        bonus_payout_micros=participant.bonus_earnings_micros,
        bonus_balance_micros=wallet.bonus_balance_micros,
    )


STORE_ITEMS = {
    "magnet": {"price_micros": 250_000, "field": "magnets", "units": 1},
    "speed": {"price_micros": 150_000, "field": "speed_boosts", "units": 3},
    "camera": {"price_micros": 500_000, "field": "cameras", "units": 1},
    "premium_spin": {"price_micros": 100_000, "field": "premium_spins", "units": 1},
}
ARENA_POWER_PRICES_MICROS = {
    code: int(STORE_ITEMS[code]["price_micros"]) // int(STORE_ITEMS[code]["units"])
    for code in ("magnet", "speed", "camera")
}


async def purchase_store_item(db: AsyncSession, user: User, item_code: str, quantity: int) -> ShopPurchase:
    if item_code in ARENA_POWER_PRICES_MICROS:
        raise HTTPException(409, "تُشترى هذه الميزة مباشرة من الحلبة أثناء الجولة")
    item = STORE_ITEMS.get(item_code)
    if not item:
        raise HTTPException(404, "العنصر غير موجود")
    wallet = await locked_wallet(db, user.id)
    cost = int(item["price_micros"]) * quantity
    bonus_spent = spend_play_funds(wallet, cost)
    field = str(item["field"])
    setattr(wallet, field, getattr(wallet, field) + int(item["units"]) * quantity)
    purchase = ShopPurchase(user_id=user.id, item_code=item_code, quantity=quantity, cost_micros=cost)
    db.add(purchase)
    await db.flush()
    add_ledger(
        db, user_id=user.id, kind="store_purchase", amount_micros=-cost,
        bonus_amount_micros=-bonus_spent, key=f"store:{purchase.id}", details={"item_code": item_code, "quantity": quantity},
    )
    return purchase


async def purchase_arena_power(
    db: AsyncSession, *, user_id: str, round_id: str, participant_id: str, item_code: str, request_id: str,
) -> tuple[bool, int, int]:
    cost = ARENA_POWER_PRICES_MICROS.get(item_code)
    if cost is None:
        raise HTTPException(404, "الميزة غير موجودة")

    wallet = await locked_wallet(db, user_id)
    key = f"arena-power:{participant_id}:{request_id}"
    previous = await db.scalar(select(LedgerEntry).where(LedgerEntry.idempotency_key == key))
    if previous is not None:
        if (previous.details or {}).get("item_code") != item_code:
            raise HTTPException(409, "معرّف الطلب مستخدم لميزة أخرى")
        return False, wallet.balance_micros, wallet.bonus_balance_micros
    bonus_spent = spend_play_funds(wallet, cost)
    add_ledger(db, user_id=user_id, kind="arena_power_purchase", amount_micros=-cost,
               bonus_amount_micros=-bonus_spent, key=key, round_id=round_id,
               details={"item_code": item_code, "participant_id": participant_id})
    return True, wallet.balance_micros, wallet.bonus_balance_micros


async def award_bot_kill(db: AsyncSession, user_id: str, round_id: str, tier_cents: int, event_id: str) -> int:
    if get_settings().live_payments_enabled:
        raise HTTPException(409, "مكافآت اللاعبين الآليين غير متاحة")
    bounty = EntrySplit.for_tier(tier_cents).bounty_micros
    wallet = await locked_wallet(db, user_id)
    wallet.bonus_balance_micros += bounty
    add_ledger(db, user_id=user_id, kind="bot_kill_reward", amount_micros=bounty, bonus_amount_micros=bounty,
               key=f"bot-kill:{event_id}", round_id=round_id)
    add_ledger(db, user_id=None, kind="demo_treasury_bot_bounty", amount_micros=-bounty, bonus_amount_micros=-bounty,
               key=f"bot-treasury:{event_id}", round_id=round_id)
    return bounty


ROULETTE_REWARDS = (
    ("cash", 1, 1),
    ("ticket_1", 1, 1),
    ("cash", 5, 5),
    ("ticket_10", 1, 10),
    ("voucher", 1, 25),
    ("ticket_100", 1, 100),
)


async def spin_roulette(db: AsyncSession, user: User) -> RouletteReward:
    wallet = await locked_wallet(db, user.id)
    if wallet.spins < 1: raise HTTPException(409, "لا توجد لفات متاحة")
    weights = [1 / cost for _, _, cost in ROULETTE_REWARDS]
    kind, value, cost = random.choices(ROULETTE_REWARDS, weights=weights, k=1)[0]
    wallet.spins -= 1
    row = RouletteReward(user_id=user.id, reward_type=kind, reward_value=value, cost_micros=cost * MICROS_PER_CENT); db.add(row); await db.flush()
    bonus_award = value * MICROS_PER_CENT if kind == "cash" else 0
    if kind == "cash": wallet.bonus_balance_micros += bonus_award
    elif kind == "ticket_1": wallet.tickets_1 += value
    elif kind == "ticket_10": wallet.tickets_10 += value
    elif kind == "ticket_100": wallet.tickets_100 += value
    else: wallet.store_vouchers += value
    add_ledger(db, user_id=user.id, kind="roulette_reward", amount_micros=bonus_award,
               bonus_amount_micros=bonus_award, key=f"roulette:{row.id}", details={"reward_type": kind, "value": value})
    return row
