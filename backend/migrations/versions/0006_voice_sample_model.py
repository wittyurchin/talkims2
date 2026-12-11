"""voice sample model: which speaker model made each voiceprint

Revision ID: 0006
Revises: 0005
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Every voiceprint so far came from this file (voiceid.MODEL_URL), so they are kept as they are.
WESPEAKER = "wespeaker_en_voxceleb_resnet34@6928c40c3b5c"


def upgrade() -> None:
    op.add_column(
        "voice_samples",
        sa.Column("model", sa.String(length=64), nullable=False, server_default=WESPEAKER),
    )
    op.alter_column("voice_samples", "model", server_default=None)


def downgrade() -> None:
    op.drop_column("voice_samples", "model")
