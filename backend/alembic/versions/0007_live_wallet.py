"""Persist wallet event modes and withdrawal instructions."""

import sqlalchemy as sa
from alembic import context, op

revision = "0007_live_wallet"
down_revision = "0006_snake_design"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = None if context.is_offline_mode() else sa.inspect(op.get_bind())
    for table in ("ledger_entries", "rounds", "withdrawals"):
        columns = {column["name"] for column in inspector.get_columns(table)} if inspector else set()
        if "mode" not in columns:
            op.add_column(table, sa.Column("mode", sa.String(12), nullable=False, server_default="demo"))
        indexes = {index["name"] for index in inspector.get_indexes(table)} if inspector else set()
        name = f"ix_{table}_mode"
        if name not in indexes:
            op.create_index(name, table, ["mode"])

    columns = {column["name"] for column in inspector.get_columns("withdrawals")} if inspector else set()
    for column in (
        sa.Column("destination", sa.String(250), nullable=True),
        sa.Column("request_key", sa.String(36), nullable=True),
        sa.Column("payout_reference", sa.String(250), nullable=True),
    ):
        if column.name not in columns:
            op.add_column("withdrawals", column)
    constraints = {row["name"] for row in inspector.get_unique_constraints("withdrawals")} if inspector else set()
    if "uq_withdrawal_request" not in constraints:
        with op.batch_alter_table("withdrawals") as batch:
            batch.create_unique_constraint("uq_withdrawal_request", ["user_id", "request_key"])


def downgrade() -> None:
    for name in ("ledger_entries", "rounds", "withdrawals"):
        rows = sa.table(name, sa.column("mode", sa.String(12)))
        if op.get_bind().execute(sa.select(sa.literal(1)).select_from(rows).where(rows.c.mode == "live").limit(1)).first():
            raise RuntimeError(f"Cannot downgrade while live {name} records exist")
    with op.batch_alter_table("withdrawals") as batch:
        batch.drop_constraint("uq_withdrawal_request", type_="unique")
    for column in ("payout_reference", "request_key", "destination"):
        op.drop_column("withdrawals", column)
    for table in ("withdrawals", "rounds", "ledger_entries"):
        op.drop_index(f"ix_{table}_mode", table_name=table)
        op.drop_column(table, "mode")
