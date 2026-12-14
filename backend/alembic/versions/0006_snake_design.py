"""Store the player's optional flag or pixel drawing."""

import sqlalchemy as sa
from alembic import context, op

revision = "0006_snake_design"
down_revision = "0005_landscape_tiers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The initial migration uses current ORM metadata for a fresh database.
    if not context.is_offline_mode():
        existing = sa.inspect(op.get_bind()).get_columns("snake_profiles")
        if any(column["name"] == "design" for column in existing):
            return
    op.add_column("snake_profiles", sa.Column("design", sa.JSON(none_as_null=True), nullable=True))


def downgrade() -> None:
    op.drop_column("snake_profiles", "design")
