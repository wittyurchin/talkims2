"""the language model chosen on the Setup page

Revision ID: 0012
Revises: 0011
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("organisations", sa.Column("llm_model", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column("organisations", "llm_model")
