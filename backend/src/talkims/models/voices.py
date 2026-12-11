"""Voice samples: recordings and voiceprints per employee (see talkims.voiceid)."""

import uuid
from datetime import datetime

from sqlalchemy import Float, ForeignKey, LargeBinary, String
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from talkims.platform.database import Base, utcnow


class VoiceSample(Base):
    __tablename__ = "voice_samples"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), index=True
    )
    language: Mapped[str] = mapped_column(String(32))
    audio: Mapped[bytes] = mapped_column(LargeBinary)  # kept so samples can be replayed
    seconds: Mapped[float]  # of speech, pauses removed
    embedding: Mapped[list[float]] = mapped_column(ARRAY(Float))
    model: Mapped[str] = mapped_column(String(64))  # which model made it: voiceid.model_id()
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
