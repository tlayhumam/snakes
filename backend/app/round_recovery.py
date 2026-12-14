from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .economy import add_ledger, locked_wallet
from .models import AuditEvent, LedgerEntry, Participant, Round
from .transactions import run_transaction


async def void_interrupted_round(db: AsyncSession, round_id: str) -> bool:
    row = await db.get(Round, round_id, with_for_update=True)
    if row is None or row.state != "running":
        return False

    participants = (await db.scalars(
        select(Participant).where(Participant.round_id == round_id)
        .order_by(Participant.user_id, Participant.id).with_for_update()
    )).all()
    debits = (await db.scalars(
        select(LedgerEntry).where(
            LedgerEntry.round_id == round_id,
            LedgerEntry.amount_micros < 0,
            LedgerEntry.user_id.is_not(None),
            LedgerEntry.kind.in_(["round_entry", "arena_power_purchase"]),
        ).order_by(LedgerEntry.user_id, LedgerEntry.id)
    )).all()
    by_user = {}
    for entry in debits:
        by_user.setdefault(entry.user_id, []).append(entry)
    for participant in participants:
        if not participant.user_id:
            continue
        wallet = await locked_wallet(db, participant.user_id)
        for entry in by_user.pop(participant.user_id, []):
            wallet.balance_micros -= entry.amount_micros
            add_ledger(
                db, user_id=participant.user_id, kind="round_void_refund",
                amount_micros=-entry.amount_micros, key=f"void-refund:{entry.id}",
                round_id=round_id, details={"source_entry": entry.id}, mode=row.mode,
            )
        if participant.entry_source == "ticket":
            field = f"tickets_{row.tier_cents}"
            setattr(wallet, field, getattr(wallet, field) + 1)
        if participant.state != "cashed_out":
            participant.state = "voided"
            participant.round_score_micros = 0

    await db.flush()
    net = int(await db.scalar(
        select(func.coalesce(func.sum(LedgerEntry.amount_micros), 0))
        .where(LedgerEntry.round_id == round_id)
    ))
    add_ledger(
        db, user_id=None, kind="round_void_reconciliation", amount_micros=-net,
        key=f"void-fund:{round_id}", round_id=round_id,
        details={"reason": "interrupted_round"}, mode=row.mode,
    )
    row.state = "voided"
    row.ended_at = datetime.now(timezone.utc)
    db.add(AuditEvent(action="round.voided", target_type="round", target_id=round_id,
                      details={"reason": "interrupted_round", "participants": len(participants)}))
    return True


async def recover_interrupted_rounds() -> None:
    async def work(db: AsyncSession) -> None:
        identities = (await db.scalars(
            select(Round.id).where(Round.state == "running").order_by(Round.id)
        )).all()
        for identity in identities:
            await void_interrupted_round(db, identity)
    await run_transaction(work)
