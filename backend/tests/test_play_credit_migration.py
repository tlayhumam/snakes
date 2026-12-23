from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.database import Base
from app.models import AppSetting, AuditEvent, Deposit, Kill, LedgerEntry, Participant, ReferralReward, Round, User, Wallet, Withdrawal
from app.play_credit_migration import (
    AUDIT_ACTION, MIGRATION_KEY, MigrationBlocked, apply_legacy_play_credit, plan_legacy_play_credit,
)


EXPECTED_CASH = 10_000_000
BACKUP = "s3-snapshot-verified"


class MigrationSession:
    def __init__(self, database):
        self.database = database

    async def get(self, model, key, *, with_for_update=False):
        return self.database.get(model, key, with_for_update=with_for_update)

    async def scalars(self, statement):
        return self.database.scalars(statement)

    async def execute(self, statement):
        return self.database.execute(statement)

    async def flush(self):
        self.database.flush()

    def add(self, row):
        self.database.add(row)


def ledger(key, kind, amount, *, user_id=None, details=None, round_id=None):
    return LedgerEntry(
        kind=kind, idempotency_key=key, user_id=user_id, amount_micros=amount, details=details, round_id=round_id, mode="live",
    )


@pytest.fixture
def snapshot():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as database:
        database.add_all([
            User(id="cash", display_name="Real funds", password_hash="test", referral_code="CASH", has_funded=True),
            User(id="bonus", display_name="Play funds", password_hash="test", referral_code="BONUS", has_funded=True),
            Wallet(user_id="cash", balance_micros=10_026_875, tickets_1=3),
            Wallet(user_id="bonus", balance_micros=30_000, tickets_1=2),
            Deposit(
                id="deposit", user_id="cash", status="completed", mode="live", method="coinpayments",
                provider_invoice_id="verified-invoice", amount_micros=EXPECTED_CASH,
            ),
            Deposit(id="pending", user_id="bonus", status="pending", mode="live", method="coinpayments", amount_micros=EXPECTED_CASH),
            AuditEvent(action="deposit.hosted_settlement", target_type="deposit", target_id="deposit", details={
                "provider_invoice_id": "verified-invoice", "user_id": "cash", "amount_micros": EXPECTED_CASH,
            }),
            AuditEvent(action="deposit.hosted_settlement", target_type="deposit", target_id="removed-test-deposit"),
            Withdrawal(id="rejected", user_id="bonus", status="rejected", mode="live", method="coinpayments", amount_micros=50_000),
            Round(id="history", tier_cents=1, state="complete", cash_star_rewards=False),
            Participant(
                id="winner", user_id="cash", round_id="history", display_name="Real funds", state="survived",
                entry_source="ticket", bounty_micros=5_000, platform_micros=0, earnings_micros=6_875, round_score_micros=6_875,
            ),
            Participant(
                id="loser", user_id="bonus", round_id="history", display_name="Play funds", state="eliminated",
                bounty_micros=5_000, platform_micros=5_000,
            ),
            Kill(round_id="history", killer_participant_id="winner", victim_participant_id="loser", bounty_micros=8_000),
            ledger("deposit:deposit", "coinpayments_deposit", EXPECTED_CASH, user_id="cash",
                   details={"provider_invoice_id": "verified-invoice"}),
            ledger("roulette:cash", "roulette_reward", 20_000, user_id="cash"),
            ledger("entry:winner", "round_entry", 0, user_id="cash", round_id="history"),
            ledger("round_winner_payout:winner", "round_winner_payout", 6_875, user_id="cash", round_id="history"),
            ledger("ticket-bounty:winner", "ticket_bounty_funding", -5_000, round_id="history"),
            ledger("platform-entry:loser", "platform_entry_share", 5_000, round_id="history"),
            ledger("admin-wallet:bonus", "admin_wallet_adjustment", 90_000, user_id="bonus"),
            ledger("entry:loser", "round_entry", -10_000, user_id="bonus", round_id="history"),
            ledger("arena-power:loser", "arena_power_purchase", -50_000, user_id="bonus", round_id="history"),
            ledger("withdrawal:rejected", "withdrawal_hold", -50_000, user_id="bonus"),
            ledger("withdrawal-refund:rejected", "withdrawal_refund", 50_000, user_id="bonus"),
        ])
        database.commit()
        yield database, MigrationSession(database)
    engine.dispose()


async def test_backfill_preserves_only_verified_cash_and_uses_audited_idempotency(snapshot):
    database, db = snapshot
    plan = await plan_legacy_play_credit(db, expected_cash_micros=EXPECTED_CASH)
    assert plan["status"] == "ready"
    assert plan["cash_after_micros"] == EXPECTED_CASH
    assert plan["bonus_after_micros"] == 56_875
    assert plan["verified_deposit_count"] == 1
    assert plan["rejected_withdrawal_count"] == 1
    assert plan["funding_flags_reset_count"] == 1
    assert plan["funding_flags_enabled_count"] == 0
    assert database.get(AppSetting, MIGRATION_KEY) is None
    assert database.get(Wallet, "bonus").balance_micros == 30_000
    assert database.get(User, "bonus").has_funded
    assert plan == await plan_legacy_play_credit(db)
    arguments = dict(digest=plan["digest"], backup_ref=BACKUP, expected_cash_micros=EXPECTED_CASH)

    applied = await apply_legacy_play_credit(db, **arguments)
    database.commit()
    assert applied["status"] == "applied"
    assert applied["wallet_total_micros"] == 10_056_875
    assert applied["backup_ref"] == BACKUP
    real, play = (database.get(Wallet, key) for key in ("cash", "bonus"))
    assert (real.balance_micros, real.bonus_balance_micros, real.tickets_1) == (10_000_000, 26_875, 3)
    assert (play.balance_micros, play.bonus_balance_micros, play.tickets_1) == (0, 30_000, 2)
    assert database.get(User, "cash").has_funded
    assert not database.get(User, "bonus").has_funded

    preserved = {"deposit:deposit", "withdrawal:rejected", "withdrawal-refund:rejected"}
    for row in database.scalars(select(LedgerEntry)):
        assert row.bonus_amount_micros == (0 if row.idempotency_key in preserved else row.amount_micros)
    winner = database.get(Participant, "winner")
    assert winner.bonus_earnings_micros == winner.bonus_round_score_micros == 6_875
    assert winner.bonus_bounty_micros == 5_000
    assert database.get(Participant, "loser").bonus_platform_micros == 5_000
    assert database.scalar(select(Kill)).bonus_bounty_micros == 8_000

    result = await apply_legacy_play_credit(db, **arguments)
    assert result == {**applied, "status": "already_applied"} == await plan_legacy_play_credit(db)
    assert database.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.action == AUDIT_ACTION)) == 1
    audit = database.scalar(select(AuditEvent).where(AuditEvent.action == AUDIT_ACTION))
    assert audit.details["digest"] == plan["digest"]
    assert audit.details["backup_ref"] == BACKUP
    with pytest.raises(MigrationBlocked, match="different plan or backup"):
        await apply_legacy_play_credit(db, **{**arguments, "backup_ref": "another-backup"})


async def test_apply_refuses_to_change_data_after_plan_drift(snapshot):
    database, db = snapshot
    plan = await plan_legacy_play_credit(db)
    database.get(Wallet, "bonus").balance_micros += 1
    database.add(ledger("roulette:late", "roulette_reward", 1, user_id="bonus"))
    database.commit()
    with pytest.raises(MigrationBlocked, match="data changed"):
        await apply_legacy_play_credit(db, digest=plan["digest"], backup_ref=BACKUP)
    assert database.get(AppSetting, MIGRATION_KEY) is None
    assert database.get(Wallet, "bonus").balance_micros == 30_001
    assert database.get(Wallet, "bonus").bonus_balance_micros == 0


@pytest.mark.parametrize(("scenario", "error"), [
    ("cash_star_round", "Cash-star rounds cannot be reclassified"),
    ("waiting_round", "Active legacy rounds"),
    ("running_round", "Active legacy rounds"),
    ("pending_withdrawal", "Legacy withdrawal .* is pending"),
    ("approved_withdrawal", "Legacy withdrawal .* is approved"),
    ("unmatched_withdrawal", "matched hold and refund"),
    ("locked_wallet", "withdrawal holds or negative balances"),
    ("unknown_kind", "Unknown legacy ledger kind"),
    ("spent_cash", "Verified depositor has a historical debit"),
    ("paid_player", "Verified depositor has a historical non-ticket entry"),
    ("activation_stamp", "non-depositor has referral activation history"),
    ("activation_reward", "non-depositor has referral activation history"),
    ("stale_credit", "play credit without the completed"),
    ("unverified_deposit", "Unverified or reversed live deposit"),
    ("reversed_deposit", "Unverified or reversed live deposit"),
    ("ledger_mismatch", "wallet and ledger totals disagree"),
])
async def test_plan_blocks_unreconciled_legacy_states(snapshot, scenario, error):
    database, db = snapshot
    wallet = database.get(Wallet, "bonus")
    if scenario == "cash_star_round":
        database.get(Round, "history").cash_star_rewards = True
    elif scenario in {"waiting_round", "running_round"}:
        database.get(Round, "history").state = scenario.removesuffix("_round")
    elif scenario in {"pending_withdrawal", "approved_withdrawal"}:
        database.get(Withdrawal, "rejected").status = scenario.removesuffix("_withdrawal")
    elif scenario == "unmatched_withdrawal":
        database.get(Withdrawal, "rejected").amount_micros += 1
    elif scenario == "locked_wallet":
        wallet.locked_micros = 5_000
    elif scenario == "unknown_kind":
        database.add(ledger("unknown", "unknown", 0, user_id="bonus"))
    elif scenario == "spent_cash":
        database.add(ledger("entry:unsafe", "round_entry", -1, user_id="cash"))
        database.get(Wallet, "cash").balance_micros -= 1
    elif scenario == "paid_player":
        database.get(Participant, "winner").entry_source = "cash"
    elif scenario == "activation_stamp":
        database.get(User, "bonus").referral_activated_at = datetime.now(timezone.utc)
    elif scenario == "activation_reward":
        database.add(ReferralReward(referrer_id="cash", referred_id="bonus", kind="activation"))
    elif scenario == "stale_credit":
        wallet.bonus_balance_micros = 1
    elif scenario == "unverified_deposit":
        orphaned_proof = database.scalar(select(AuditEvent).where(AuditEvent.target_id == "deposit"))
        database.delete(orphaned_proof)
    elif scenario == "reversed_deposit":
        database.add(AuditEvent(action="deposit.reversal_reported", target_type="deposit", target_id="deposit"))
    elif scenario == "ledger_mismatch":
        wallet.balance_micros += 1
    database.commit()
    with pytest.raises(MigrationBlocked, match=error):
        await plan_legacy_play_credit(db)
    assert database.get(AppSetting, MIGRATION_KEY) is None


async def test_expected_cash_and_backup_are_checked(snapshot):
    _, db = snapshot
    with pytest.raises(MigrationBlocked, match="Expected 999"):
        await plan_legacy_play_credit(db, expected_cash_micros=999)
    plan = await plan_legacy_play_credit(db)
    with pytest.raises(MigrationBlocked, match="backup reference"):
        await apply_legacy_play_credit(db, digest=plan["digest"], backup_ref="")
