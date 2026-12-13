"""demo: keep each PIN visible to admins on the People tab (the hash still checks it)

Revision ID: 0010
Revises: 0009
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DEMO_PINS = {  # identity/seed.py: test values for the fictional demo employees
    "ACM-001": "481537", "ACM-002": "602948", "ACM-003": "735160",
    "ACM-004": "518273", "ACM-005": "264019",
}  # fmt: skip


def upgrade() -> None:
    op.add_column("employees", sa.Column("pin", sa.String(16), nullable=True))
    for code, pin in DEMO_PINS.items():
        op.execute(
            sa.text(
                "UPDATE employees SET pin = :pin WHERE code = :code AND pin_hash IS NOT NULL"
            ).bindparams(pin=pin, code=code)
        )


def downgrade() -> None:
    op.drop_column("employees", "pin")
