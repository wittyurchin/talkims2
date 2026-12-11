"""conversation lines

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-11 12:14:44.757212
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "conversation_lines",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("room", sa.String(length=128), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=True),
        sa.Column("interrupted", sa.Boolean(), nullable=False),
        sa.Column("spoken_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["employee_id"], ["employees.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_conversation_lines_room"), "conversation_lines", ["room"], unique=False
    )
    op.create_index(
        op.f("ix_conversation_lines_spoken_at"), "conversation_lines", ["spoken_at"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_conversation_lines_spoken_at"), table_name="conversation_lines")
    op.drop_index(op.f("ix_conversation_lines_room"), table_name="conversation_lines")
    op.drop_table("conversation_lines")
