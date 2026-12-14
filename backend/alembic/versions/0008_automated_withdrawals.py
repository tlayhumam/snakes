"""Persist withdrawal quotes and automated payout state."""

import sqlalchemy as sa
from alembic import context, op

revision = "0008_automated_withdrawals"
down_revision = "0007_live_wallet"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = None if context.is_offline_mode() else sa.inspect(op.get_bind())
    if inspector is None or "withdrawal_quotes" not in inspector.get_table_names():
        op.create_table(
            "withdrawal_quotes",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("amount_micros", sa.BigInteger(), nullable=False),
            sa.Column("fee_micros", sa.BigInteger(), nullable=False),
            sa.Column("payout_currency", sa.String(24), nullable=False),
            sa.Column("payout_address", sa.String(250), nullable=False),
            sa.Column("payout_tag", sa.String(128), nullable=True),
            sa.Column("payout_amount_units", sa.BigInteger(), nullable=False),
            sa.Column("payout_fee_units", sa.BigInteger(), nullable=False),
            sa.Column("payout_rate_usd", sa.String(64), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
    inspector = None if context.is_offline_mode() else sa.inspect(op.get_bind())
    indexes = {index["name"] for index in inspector.get_indexes("withdrawal_quotes")} if inspector else set()
    for name in ("user_id", "expires_at"):
        index_name = f"ix_withdrawal_quotes_{name}"
        if index_name not in indexes:
            op.create_index(index_name, "withdrawal_quotes", [name])

    columns = {column["name"] for column in inspector.get_columns("withdrawals")} if inspector else set()
    additions = (
        sa.Column("automation", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("quote_id", sa.String(36), nullable=True),
        sa.Column("payout_currency", sa.String(24), nullable=True),
        sa.Column("payout_address", sa.String(250), nullable=True),
        sa.Column("payout_tag", sa.String(128), nullable=True),
        sa.Column("payout_amount_units", sa.BigInteger(), nullable=True),
        sa.Column("payout_fee_units", sa.BigInteger(), nullable=True),
        sa.Column("payout_rate_usd", sa.String(64), nullable=True),
        sa.Column("provider_withdrawal_id", sa.String(128), nullable=True),
        sa.Column("provider_status", sa.Integer(), nullable=True),
        sa.Column("provider_error", sa.String(160), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    for column in additions:
        if column.name not in columns:
            op.add_column("withdrawals", column)

    inspector = None if context.is_offline_mode() else sa.inspect(op.get_bind())
    constraints = {row["name"] for row in inspector.get_unique_constraints("withdrawals")} if inspector else set()
    foreign_keys = {row["name"] for row in inspector.get_foreign_keys("withdrawals")} if inspector else set()
    with op.batch_alter_table("withdrawals") as batch:
        if "uq_withdrawal_quote" not in constraints:
            batch.create_unique_constraint("uq_withdrawal_quote", ["quote_id"])
        if "uq_withdrawal_provider" not in constraints:
            batch.create_unique_constraint("uq_withdrawal_provider", ["provider_withdrawal_id"])
        if "fk_withdrawals_quote" not in foreign_keys:
            batch.create_foreign_key("fk_withdrawals_quote", "withdrawal_quotes", ["quote_id"], ["id"])
    indexes = {index["name"] for index in inspector.get_indexes("withdrawals")} if inspector else set()
    if "ix_withdrawals_automation_status" not in indexes:
        op.create_index("ix_withdrawals_automation_status", "withdrawals", ["automation", "status"])


def downgrade() -> None:
    withdrawals = sa.table("withdrawals", sa.column("automation", sa.Boolean()))
    used = op.get_bind().execute(
        sa.select(sa.literal(1)).select_from(withdrawals).where(withdrawals.c.automation.is_(True)).limit(1)
    ).first()
    if used:
        raise RuntimeError("Cannot downgrade while automated withdrawal records exist")
    op.drop_index("ix_withdrawals_automation_status", table_name="withdrawals")
    with op.batch_alter_table("withdrawals") as batch:
        batch.drop_constraint("fk_withdrawals_quote", type_="foreignkey")
        batch.drop_constraint("uq_withdrawal_provider", type_="unique")
        batch.drop_constraint("uq_withdrawal_quote", type_="unique")
        for name in (
            "updated_at", "submitted_at", "provider_error", "provider_status", "provider_withdrawal_id",
            "payout_rate_usd", "payout_fee_units", "payout_amount_units", "payout_tag", "payout_address",
            "payout_currency", "quote_id", "automation",
        ):
            batch.drop_column(name)
    op.drop_index("ix_withdrawal_quotes_expires_at", table_name="withdrawal_quotes")
    op.drop_index("ix_withdrawal_quotes_user_id", table_name="withdrawal_quotes")
    op.drop_table("withdrawal_quotes")
