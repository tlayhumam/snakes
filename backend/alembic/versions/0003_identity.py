"""Add phone sign-in and public SNK identifiers.

Revision ID: 0003_identity
"""

from secrets import token_hex

from alembic import op
import sqlalchemy as sa

revision = "0003_identity"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {column["name"]: column for column in sa.inspect(bind).get_columns("users")}
    if "phone" not in columns:
        op.add_column("users", sa.Column("phone", sa.String(16), nullable=True))
    if "snk_id" not in columns:
        op.add_column("users", sa.Column("snk_id", sa.String(28), nullable=True))

    users = sa.table("users", sa.column("id", sa.String(36)), sa.column("snk_id", sa.String(28)))
    missing_id = users.c.snk_id.is_(None)
    while True:
        user_ids = bind.execute(sa.select(users.c.id).where(missing_id).limit(500)).scalars().all()
        if not user_ids:
            break
        bind.execute(
            users.update().where(users.c.id == sa.bindparam("existing_user_id"), missing_id),
            [{"existing_user_id": user_id, "snk_id": f"SNK-{token_hex(12).upper()}"} for user_id in user_ids],
        )

    indexes = {index["name"] for index in sa.inspect(bind).get_indexes("users")}
    for column in ("phone", "snk_id"):
        index_name = f"ix_users_{column}"
        if index_name not in indexes:
            op.create_index(index_name, "users", [column], unique=True)
    if columns.get("snk_id", {}).get("nullable", True):
        op.alter_column("users", "snk_id", existing_type=sa.String(28), nullable=False)
    if not columns["email"]["nullable"]:
        op.alter_column("users", "email", existing_type=sa.String(254), nullable=True)


def downgrade() -> None:
    users = sa.table("users", sa.column("email", sa.String(254)))
    if op.get_bind().execute(sa.select(sa.literal(1)).select_from(users).where(users.c.email.is_(None)).limit(1)).first():
        raise RuntimeError("Cannot downgrade identity while phone-only accounts exist")
    op.alter_column("users", "email", existing_type=sa.String(254), nullable=False)
    for column in ("snk_id", "phone"):
        op.drop_index(f"ix_users_{column}", table_name="users")
        op.drop_column("users", column)
