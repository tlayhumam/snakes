"""Track hosted deposits independently of historical demo deposits."""

import sqlalchemy as sa
from alembic import context, op

revision = "0004_hosted_deposits"
down_revision = "0003_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Revision 0001 uses current ORM metadata for a fresh database.
    inspector = None if context.is_offline_mode() else sa.inspect(op.get_bind())
    existing_wallet = {col["name"] for col in inspector.get_columns("wallets")} if inspector else set()
    if "hosted_deposit_micros" not in existing_wallet:
        op.add_column("wallets", sa.Column("hosted_deposit_micros", sa.BigInteger(), nullable=False, server_default="0"))

    existing_deposit = {col["name"] for col in inspector.get_columns("deposits")} if inspector else set()
    for column in (
        sa.Column("mode", sa.String(12), nullable=False, server_default="demo"),
        sa.Column("request_key", sa.String(36), nullable=True),
        sa.Column("provider_invoice_id", sa.String(128), nullable=True),
        sa.Column("checkout_url", sa.String(2048), nullable=True),
    ):
        if column.name not in existing_deposit:
            op.add_column("deposits", column)

    unique_names = {row["name"] for row in inspector.get_unique_constraints("deposits")} if inspector else set()
    if "uq_deposit_request" not in unique_names:
        op.create_unique_constraint("uq_deposit_request", "deposits", ["user_id", "method", "request_key"])
    if "uq_deposit_provider_invoice" not in unique_names:
        op.create_unique_constraint("uq_deposit_provider_invoice", "deposits", ["provider_invoice_id"])


def downgrade() -> None:
    deposits = sa.table("deposits", sa.column("mode", sa.String(12)))
    if op.get_bind().execute(sa.select(sa.literal(1)).select_from(deposits).where(deposits.c.mode == "live").limit(1)).first():
        raise RuntimeError("Cannot downgrade while hosted deposit records exist")
    op.drop_constraint("uq_deposit_provider_invoice", "deposits", type_="unique")
    op.drop_constraint("uq_deposit_request", "deposits", type_="unique")
    for column in ("checkout_url", "provider_invoice_id", "request_key", "mode"):
        op.drop_column("deposits", column)
    op.drop_column("wallets", "hosted_deposit_micros")
