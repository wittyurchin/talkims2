"""inventory moves to InvenTree: drop the materials, stock and material request tables

Revision ID: 0007
Revises: 0006
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ("material_requests", "stock", "materials"):
        op.drop_table(table)


def downgrade() -> None:
    raise NotImplementedError("inventory lives in InvenTree now (talkims/inventree.py)")
