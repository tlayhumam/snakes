"""Track non-withdrawable credit separately throughout wallet and arena settlement.

This additive migration preserves historical cash classifications. Previously
settled games did not retain promotional provenance and cannot be reclassified
reliably. All new entries and rewards explicitly record their promotional share.
"""

import sqlalchemy as sa
from alembic import context, op

revision = "0009_play_credit"
down_revision = "0008_automated_withdrawals"
branch_labels = None
depends_on = None

ADDITIONS = {
    "wallets": ("bonus_balance_micros",),
    "ledger_entries": ("bonus_amount_micros",),
    "participants": (
        "bonus_bounty_micros", "bonus_platform_micros",
        "bonus_earnings_micros", "bonus_round_score_micros",
    ),
    "kills": ("bonus_bounty_micros",),
}


def upgrade() -> None:
    for table, names in ADDITIONS.items():
        inspector = None if context.is_offline_mode() else sa.inspect(op.get_bind())
        columns = {column["name"] for column in inspector.get_columns(table)} if inspector else set()
        for name in names:
            if name not in columns:
                op.add_column(table, sa.Column(name, sa.BigInteger(), nullable=False, server_default="0"))


def downgrade() -> None:
    # Dropping provenance after any credit activity would silently turn credit
    # into cash or destroy balances. Restore an application backup instead.
    connection = op.get_bind()
    for table, names in ADDITIONS.items():
        expression = sa.table(table, *(sa.column(name, sa.BigInteger()) for name in names))
        used = connection.execute(sa.select(sa.literal(1)).select_from(expression)
                                  .where(sa.or_(*(expression.c[name] != 0 for name in names))).limit(1)).first()
        if used:
            raise RuntimeError("Cannot discard money provenance after play-credit activity")
    for table, names in reversed(tuple(ADDITIONS.items())):
        for name in reversed(names):
            op.drop_column(table, name)
