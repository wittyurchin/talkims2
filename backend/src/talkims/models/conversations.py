"""Call transcripts: one row per line said, by the caller or the agent."""

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from talkims.platform.database import Base


class ConversationLine(Base):
    __tablename__ = "conversation_lines"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    room: Mapped[str] = mapped_column(String(128), index=True)  # one LiveKit room per call
    role: Mapped[str] = mapped_column(String(16))  # "user" or "assistant"
    text: Mapped[str] = mapped_column(Text)
    # Who the caller was recognised as when they said it (None: not recognised).
    employee_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("employees.id", ondelete="SET NULL")
    )
    interrupted: Mapped[bool] = mapped_column(default=False)
    spoken_at: Mapped[datetime] = mapped_column(index=True)
