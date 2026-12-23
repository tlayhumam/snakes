"""Version arena prizes so new rounds award cash for every collected star."""

import sqlalchemy as sa
from alembic import context, op

revision = "0010_cash_star_prizes"
down_revision = "0009_play_credit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = None if context.is_offline_mode() else sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("rounds")} if inspector else set()
    if "cash_star_rewards" not in columns:
        op.add_column("rounds", sa.Column("cash_star_rewards", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    rounds = sa.table("rounds", sa.column("cash_star_rewards", sa.Boolean()))
    used = op.get_bind().execute(sa.select(sa.literal(1)).select_from(rounds)
                                .where(rounds.c.cash_star_rewards.is_(True)).limit(1)).first()
    if used:
        raise RuntimeError("Cannot discard the payout policy after cash-star rounds exist")
    op.drop_column("rounds", "cash_star_rewards")
