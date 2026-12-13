"""The Tests tab's ticks: which of the voice agent's test questions were tried and work."""

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from talkims.platform.database import Base


class CheckedQuestion(Base):
    __tablename__ = "checked_questions"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)  # the question's id
