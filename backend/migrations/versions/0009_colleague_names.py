"""the AI colleagues' names, set on the Setup page

Revision ID: 0009
Revises: 0008
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "organisations",
        sa.Column("colleague_names", JSONB, nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    op.drop_column("organisations", "colleague_names")
