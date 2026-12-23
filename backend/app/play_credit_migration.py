"""Reclassify legacy wallet money while the API and payout worker are stopped."""

import argparse
import asyncio
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .database import SessionLocal, engine
from .models import (
    AppSetting, AuditEvent, Deposit, Kill, LedgerEntry, Participant, ReferralReward, Round, User, Wallet, Withdrawal,
)
from .transactions import run_transaction


MIGRATION_KEY = "legacy_play_credit_v1"
AUDIT_ACTION = "wallet.legacy_play_credit_reclassified"
ACTIVE_ROUND_STATES = {"waiting", "starting", "running"}
PROVIDER_AUDIT_ACTIONS = {"deposit.hosted_settlement", "deposit.reversal_reported"}
USER_KINDS = {
    "admin_wallet_adjustment", "arena_power_purchase", "bot_kill_reward", "coinpayments_deposit",
    "demo_deposit", "kill_reward", "payment_reversal_review", "referral_commission", "registration_bonus",
    "roulette_reward", "round_cashout", "round_entry", "round_score_banked", "round_void_refund",
    "round_winner_payout", "store_purchase", "survivor_refund", "withdrawal_hold", "withdrawal_refund",
}
PLATFORM_KINDS = {
    "demo_ticket_bounty_funding", "demo_treasury_bot_bounty", "platform_entry_share",
    "referral_commission_cost", "round_fund", "round_void_reconciliation", "ticket_bounty_funding",
    "unclaimed_bounty", "withdrawal_fee",
}
PARTICIPANT_AMOUNT_FIELDS = ("bounty_micros", "platform_micros", "earnings_micros", "round_score_micros")


class MigrationBlocked(RuntimeError):
    """A legacy state requires review before any financial rows can change."""


@dataclass
class LegacyPlan:
    summary: dict
    users: list[User]
    wallets: list[Wallet]
    ledger: list[LedgerEntry]
    participants: list[Participant]
    kills: list[Kill]
    cash_by_user: dict[str, int]
    cash_ledger_ids: set[str]


async def ordered_rows(db: AsyncSession, model, key, *, lock: bool, filters: tuple = ()):
    statement = select(model).where(*filters).order_by(key)
    if lock:
        statement = statement.with_for_update()
    return list(await db.scalars(statement))


def verify_expected_cash(actual: int, expected: int | None) -> None:
    if expected is not None and actual != expected:
        raise MigrationBlocked(f"Expected {expected} verified cash micros; found {actual}")


def cash_sources(
    deposits: list[Deposit], withdrawals: list[Withdrawal], ledger: list[LedgerEntry], audits: list[AuditEvent],
) -> tuple[dict[str, int], set[str], int]:
    by_key = {entry.idempotency_key: entry for entry in ledger}
    deposit_audits = defaultdict(list)
    for event in audits:
        deposit_audits[event.target_id].append(event)
    cash_by_user = defaultdict(int)
    cash_ids = set()
    verified_count = 0
    for row in deposits:
        if row.status != "completed" or row.mode != "live":
            continue
        entry = by_key.get(f"deposit:{row.id}")
        proof = {
            "provider_invoice_id": row.provider_invoice_id, "amount_micros": row.amount_micros, "user_id": row.user_id,
        }
        events = deposit_audits[row.id]
        confirmed = any(
            event.action == "deposit.hosted_settlement"
            and all((event.details or {}).get(key) == value for key, value in proof.items())
            for event in events
        )
        reversed_payment = any(event.action == "deposit.reversal_reported" for event in events)
        if (
            row.method != "coinpayments" or not row.provider_invoice_id or row.amount_micros <= 0
            or entry is None or entry.kind != "coinpayments_deposit" or entry.mode != "live"
            or entry.user_id != row.user_id or entry.amount_micros != row.amount_micros
            or (entry.details or {}).get("provider_invoice_id") != row.provider_invoice_id
            or not confirmed or reversed_payment
        ):
            raise MigrationBlocked(f"Unverified or reversed live deposit {row.id}")
        cash_by_user[row.user_id] += row.amount_micros
        cash_ids.add(entry.id)
        verified_count += 1

    for row in withdrawals:
        if row.status != "rejected":
            raise MigrationBlocked(f"Legacy withdrawal {row.id} is {row.status}")
        if row.amount_micros <= 0:
            raise MigrationBlocked(f"Invalid legacy withdrawal amount for {row.id}")
        for key, kind, amount in (
            (f"withdrawal:{row.id}", "withdrawal_hold", -row.amount_micros),
            (f"withdrawal-refund:{row.id}", "withdrawal_refund", row.amount_micros),
        ):
            entry = by_key.get(key)
            if entry is None or (entry.kind, entry.mode, entry.user_id, entry.amount_micros) != (
                kind, row.mode, row.user_id, amount,
            ):
                raise MigrationBlocked(f"Legacy withdrawal {row.id} does not have a matched hold and refund")
            cash_ids.add(entry.id)
    return dict(cash_by_user), cash_ids, verified_count


async def _build_plan(db: AsyncSession, *, expected_cash_micros: int | None, lock: bool) -> LegacyPlan:
    users = await ordered_rows(db, User, User.id, lock=lock)
    wallets = await ordered_rows(db, Wallet, Wallet.user_id, lock=lock)
    rounds = await ordered_rows(db, Round, Round.id, lock=lock)
    if any(row.cash_star_rewards for row in rounds):
        raise MigrationBlocked("Cash-star rounds cannot be reclassified as legacy promotional winnings")
    if any(row.state in ACTIVE_ROUND_STATES for row in rounds):
        raise MigrationBlocked("Active legacy rounds must finish or be reconciled before the backfill")
    withdrawals = await ordered_rows(db, Withdrawal, Withdrawal.id, lock=lock)
    deposits = await ordered_rows(db, Deposit, Deposit.id, lock=lock)
    ledger = await ordered_rows(db, LedgerEntry, LedgerEntry.id, lock=lock)
    participants = await ordered_rows(db, Participant, Participant.id, lock=lock)
    kills = await ordered_rows(db, Kill, Kill.id, lock=lock)
    audits = await ordered_rows(db, AuditEvent, AuditEvent.id, lock=lock, filters=(
        AuditEvent.target_type == "deposit", AuditEvent.action.in_(PROVIDER_AUDIT_ACTIONS),
    ))
    activations = await ordered_rows(db, ReferralReward, ReferralReward.id, lock=lock, filters=(
        ReferralReward.kind == "activation",
    ))
    if any(wallet.locked_micros or wallet.balance_micros < 0 for wallet in wallets):
        raise MigrationBlocked("Legacy wallets contain withdrawal holds or negative balances")
    if (
        any(wallet.bonus_balance_micros for wallet in wallets)
        or any(entry.bonus_amount_micros for entry in ledger)
        or any(getattr(row, "bonus_" + field) for row in participants for field in PARTICIPANT_AMOUNT_FIELDS)
        or any(kill.bonus_bounty_micros for kill in kills)
    ):
        raise MigrationBlocked("Found play credit without the completed backfill marker")
    if (
        any(getattr(row, field) < 0 for row in participants for field in PARTICIPANT_AMOUNT_FIELDS)
        or any(kill.bounty_micros < 0 for kill in kills)
    ):
        raise MigrationBlocked("Found a negative participant or elimination amount")

    cash_by_user, cash_ids, verified_count = cash_sources(deposits, withdrawals, ledger, audits)
    if any(user.referral_activated_at is not None and user.id not in cash_by_user for user in users) or any(
        reward.referred_id not in cash_by_user for reward in activations
    ):
        raise MigrationBlocked("A non-depositor has referral activation history that requires review")
    if any(row.user_id in cash_by_user and row.entry_source != "ticket" for row in participants):
        raise MigrationBlocked("Verified depositor has a historical non-ticket entry")
    wallet_users = {wallet.user_id for wallet in wallets}
    ledger_totals = defaultdict(int)
    for entry in ledger:
        known_kinds = PLATFORM_KINDS if entry.user_id is None else USER_KINDS
        if entry.kind not in known_kinds:
            raise MigrationBlocked(f"Unknown legacy ledger kind or owner for {entry.id}: {entry.kind}")
        if entry.user_id is None:
            continue
        if entry.user_id not in wallet_users:
            raise MigrationBlocked(f"Legacy ledger row {entry.id} has no wallet")
        if entry.id not in cash_ids:
            if entry.kind in {"coinpayments_deposit", "withdrawal_hold", "withdrawal_refund"}:
                raise MigrationBlocked(f"Unmatched legacy deposit or withdrawal ledger row {entry.id}")
            if entry.user_id in cash_by_user and entry.amount_micros < 0:
                raise MigrationBlocked(f"Verified depositor has a historical debit of kind {entry.kind}")
        ledger_totals[entry.user_id] += entry.amount_micros
    for wallet in wallets:
        if wallet.balance_micros != ledger_totals[wallet.user_id]:
            raise MigrationBlocked(f"Legacy wallet and ledger totals disagree for {wallet.user_id}")
        if wallet.balance_micros < cash_by_user.get(wallet.user_id, 0):
            raise MigrationBlocked(f"Verified cash exceeds the wallet balance for {wallet.user_id}")

    fingerprint = {
        "version": MIGRATION_KEY,
        "funding_flags": [(user.id, user.has_funded, str(user.referral_activated_at)) for user in users],
        "activation_rewards": [(row.id, row.referred_id) for row in activations],
        "wallets": [(row.user_id, row.balance_micros, row.hosted_deposit_micros, row.locked_micros) for row in wallets],
        "ledger": [
            (row.id, row.user_id, row.kind, row.mode, row.amount_micros, row.idempotency_key, row.round_id)
            for row in ledger
        ],
        "rounds": [(row.id, row.state, row.mode, row.tier_cents) for row in rounds],
        "participants": [
            (row.id, row.user_id, row.round_id, row.entry_source, row.state, row.is_bot,
             *(getattr(row, field) for field in PARTICIPANT_AMOUNT_FIELDS))
            for row in participants
        ],
        "kills": [
            (row.id, row.round_id, row.killer_participant_id, row.victim_participant_id, row.bounty_micros) for row in kills
        ],
        "withdrawals": [(row.id, row.user_id, row.amount_micros, row.mode, row.status) for row in withdrawals],
        "deposits": [
            (row.id, row.user_id, row.method, row.status, row.mode, row.amount_micros, row.provider_invoice_id)
            for row in deposits
        ],
        "provider_audits": [(row.id, row.target_id, row.action) for row in audits],
        "preserved_ledger_rows": sorted(cash_ids),
    }
    total = sum(wallet.balance_micros for wallet in wallets)
    cash = sum(cash_by_user.values())
    verify_expected_cash(cash, expected_cash_micros)
    summary = {
        "digest": sha256(json.dumps(fingerprint, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
        "wallet_count": len(wallets),
        "ledger_count": len(ledger),
        "participants_count": len(participants),
        "kills_count": len(kills),
        "verified_deposit_count": verified_count,
        "rejected_withdrawal_count": len(withdrawals),
        "funding_flags_reset_count": sum(user.has_funded and user.id not in cash_by_user for user in users),
        "funding_flags_enabled_count": sum(not user.has_funded and user.id in cash_by_user for user in users),
        "wallet_total_micros": total,
        "cash_after_micros": cash,
        "bonus_after_micros": total - cash,
    }
    return LegacyPlan(summary, users, wallets, ledger, participants, kills, cash_by_user, cash_ids)


async def plan_legacy_play_credit(db: AsyncSession, *, expected_cash_micros: int | None = None) -> dict:
    marker = await db.get(AppSetting, MIGRATION_KEY)
    if marker is not None:
        verify_expected_cash(marker.value["cash_after_micros"], expected_cash_micros)
        return {**marker.value, "status": "already_applied"}
    plan = await _build_plan(db, expected_cash_micros=expected_cash_micros, lock=False)
    return {**plan.summary, "status": "ready"}


async def _verify_applied(db: AsyncSession, plan: LegacyPlan) -> None:
    funded_users = set(await db.scalars(select(User.id).where(User.has_funded.is_(True))))
    if funded_users != plan.cash_by_user.keys():
        raise MigrationBlocked("Account tier eligibility did not match verified deposits after backfill")
    wallet_columns = select(Wallet.user_id, Wallet.balance_micros, Wallet.bonus_balance_micros, Wallet.locked_micros)
    actual_wallets = (await db.execute(wallet_columns)).all()
    grouped = await db.execute(select(
        LedgerEntry.user_id, func.sum(LedgerEntry.amount_micros - LedgerEntry.bonus_amount_micros),
        func.sum(LedgerEntry.bonus_amount_micros),
    ).where(LedgerEntry.user_id.is_not(None)).group_by(LedgerEntry.user_id))
    ledger_by_user = {user_id: (int(cash), int(bonus)) for user_id, cash, bonus in grouped}
    if len(actual_wallets) != plan.summary["wallet_count"]:
        raise MigrationBlocked("Wallet set changed during backfill")
    for user_id, cash, bonus, locked in actual_wallets:
        if locked or cash != plan.cash_by_user.get(user_id, 0) or (cash, bonus) != ledger_by_user.get(user_id, (0, 0)):
            raise MigrationBlocked(f"Cash and play-credit reconciliation failed after backfill for {user_id}")
    if sum(cash + bonus for _, cash, bonus, _ in actual_wallets) != plan.summary["wallet_total_micros"]:
        raise MigrationBlocked("Total wallet value changed during backfill")


async def apply_legacy_play_credit(
    db: AsyncSession, *, digest: str, backup_ref: str, expected_cash_micros: int | None = None,
) -> dict:
    backup_ref = backup_ref.strip()
    if not re.fullmatch(r"[a-f0-9]{64}", digest) or not 1 <= len(backup_ref) <= 200 or not backup_ref.isprintable():
        raise MigrationBlocked("Apply requires a plan digest and a printable backup reference")
    marker = await db.get(AppSetting, MIGRATION_KEY, with_for_update=True)
    if marker is not None:
        verify_expected_cash(marker.value["cash_after_micros"], expected_cash_micros)
        if marker.value["digest"] != digest or marker.value["backup_ref"] != backup_ref:
            raise MigrationBlocked("Backfill is already recorded under a different plan or backup")
        return {**marker.value, "status": "already_applied"}

    plan = await _build_plan(db, expected_cash_micros=expected_cash_micros, lock=True)
    if plan.summary["digest"] != digest:
        raise MigrationBlocked("Legacy data changed after the plan. Run a fresh plan before applying")
    for user in plan.users:
        user.has_funded = user.id in plan.cash_by_user
    for wallet in plan.wallets:
        cash = plan.cash_by_user.get(wallet.user_id, 0)
        wallet.bonus_balance_micros = wallet.balance_micros - cash
        wallet.balance_micros = cash
    for entry in plan.ledger:
        if entry.id not in plan.cash_ledger_ids:
            entry.bonus_amount_micros = entry.amount_micros
    for participant in plan.participants:
        for field in PARTICIPANT_AMOUNT_FIELDS:
            setattr(participant, "bonus_" + field, getattr(participant, field))
    for kill in plan.kills:
        kill.bonus_bounty_micros = kill.bounty_micros

    await db.flush()
    await _verify_applied(db, plan)
    result = {**plan.summary, "backup_ref": backup_ref}
    db.add(AppSetting(key=MIGRATION_KEY, value=result))
    db.add(AuditEvent(action=AUDIT_ACTION, target_type="wallet", target_id=MIGRATION_KEY, details=result))
    await db.flush()
    return {**result, "status": "applied"}


async def _command(args: argparse.Namespace) -> dict:
    try:
        if args.action == "plan":
            async with SessionLocal() as db:
                return await plan_legacy_play_credit(db, expected_cash_micros=args.expected_cash_micros)
        return await run_transaction(lambda db: apply_legacy_play_credit(
            db, digest=args.digest, backup_ref=args.backup_ref, expected_cash_micros=args.expected_cash_micros,
        ))
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    plan = actions.add_parser("plan", help="Validate the legacy snapshot without writing")
    apply = actions.add_parser("apply", help="Apply a reviewed plan to the stopped database")
    for action in (plan, apply):
        action.add_argument("--expected-cash-micros", type=int)
    apply.add_argument("--digest", required=True)
    apply.add_argument("--backup-ref", required=True)
    try:
        print(json.dumps(asyncio.run(_command(parser.parse_args())), sort_keys=True))
    except MigrationBlocked as error:
        print(f"Backfill blocked: {error}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
