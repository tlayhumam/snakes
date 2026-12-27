"""Persist voice moderation metadata without recording audio or changing wallets."""

import sqlalchemy as sa
from alembic import context, op

revision = "0011_voice_moderation"
down_revision = "0010_cash_star_prizes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = None if context.is_offline_mode() else sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names()) if inspector else set()
    # The historical initial migration builds the current ORM metadata. Fresh
    # installs therefore already contain these tables before reaching 0011.
    if "voice_reports" not in tables:
        op.create_table(
            "voice_reports",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("round_id", sa.String(36), nullable=False),
            sa.Column("reporter_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("target_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("target_participant_id", sa.String(36), nullable=False),
            sa.Column("reason", sa.String(20), nullable=False),
            sa.Column("details", sa.String(500), nullable=False),
            sa.Column("status", sa.String(12), nullable=False),
            sa.Column("resolved_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("round_id", "reporter_id", "target_id", name="uq_voice_report_match_pair"),
        )
    indexes = {index["name"] for index in inspector.get_indexes("voice_reports")} if inspector else set()
    for column in ("round_id", "reporter_id", "target_id", "status", "created_at"):
        name = "ix_voice_reports_" + column
        if name not in indexes:
            op.create_index(name, "voice_reports", [column])
    if "voice_bans" not in tables:
        op.create_table(
            "voice_bans",
            sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("banned", sa.Boolean(), server_default=sa.false(), nullable=False),
            sa.Column("reason", sa.String(200), nullable=False),
            sa.Column("updated_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
    indexes = {index["name"] for index in inspector.get_indexes("voice_bans")} if inspector else set()
    if "ix_voice_bans_banned" not in indexes:
        op.create_index("ix_voice_bans_banned", "voice_bans", ["banned"])


def downgrade() -> None:
    op.drop_table("voice_bans")
    op.drop_table("voice_reports")
