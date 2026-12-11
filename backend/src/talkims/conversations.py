"""Transcript of every call: one row per line said, by the caller or the agent.

The agent worker posts each line here as it happens (it never touches the database).
"""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import ForeignKey, String, Text, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from talkims.identity.models import Employee
from talkims.platform.database import Base, get_db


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


class LineIn(BaseModel):
    room: str = Field(max_length=128)
    role: str = Field(pattern="^(user|assistant)$")
    text: str = Field(min_length=1)
    employee_id: uuid.UUID | None = None
    interrupted: bool = False
    spoken_at: datetime


router = APIRouter(prefix="/api/conversations", tags=["conversations"])


@router.post("", status_code=204)
def add_line(line: LineIn, db: Session = Depends(get_db)) -> None:
    db.add(ConversationLine(**line.model_dump()))
    db.commit()


@router.get("")
def recent_calls(limit: int = 20, db: Session = Depends(get_db)) -> list[dict]:
    """The latest calls, newest first, each with its lines in order."""
    latest = (
        select(ConversationLine.room)
        .group_by(ConversationLine.room)
        .order_by(func.max(ConversationLine.spoken_at).desc())
        .limit(limit)
    )
    rows = db.execute(
        select(ConversationLine, Employee.name)
        .outerjoin(Employee, Employee.id == ConversationLine.employee_id)
        .where(ConversationLine.room.in_(latest))
        .order_by(ConversationLine.spoken_at)
    ).all()
    calls: dict[str, dict] = {}
    for line, name in rows:
        call = calls.setdefault(
            line.room, {"room": line.room, "started_at": line.spoken_at, "lines": []}
        )
        call["lines"].append(
            {
                "role": line.role,
                "text": line.text,
                "employee": name,  # who the call was with (recognised caller)
                "interrupted": line.interrupted,
                "spoken_at": line.spoken_at,
            }
        )
    return sorted(calls.values(), key=lambda c: c["started_at"], reverse=True)
