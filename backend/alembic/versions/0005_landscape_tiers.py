"""Install the seven landscape lobby tiers."""

from alembic import op
from sqlalchemy import Boolean, Integer, String, column, select, table

revision = "0005_landscape_tiers"
down_revision = "0004_hosted_deposits"
branch_labels = None
depends_on = None

TIERS = {1: "مبتدئ", 10: "عادي", 50: "محترف", 100: "ممتاز", 200: "أسطوري", 300: "نخبة", 500: "ملكي"}
tiers = table("tiers", column("cents", Integer), column("enabled", Boolean), column("label_ar", String))


def upgrade() -> None:
    db = op.get_bind()
    existing = set(db.execute(select(tiers.c.cents)).scalars())
    for cents, label in TIERS.items():
        if cents not in existing:
            db.execute(tiers.insert().values(cents=cents, enabled=True, label_ar=label))


def downgrade() -> None:
    op.execute(tiers.delete().where(tiers.c.cents.in_([50, 200, 300, 500])))
