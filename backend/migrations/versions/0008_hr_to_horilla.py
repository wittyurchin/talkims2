"""leave moves to Horilla HR: drop the leave balance and leave request tables

Revision ID: 0008
Revises: 0007
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ("leave_requests", "leave_balances"):
        op.drop_table(table)


def downgrade() -> None:
    raise NotImplementedError("leave lives in Horilla HR now (talkims/horilla.py)")
