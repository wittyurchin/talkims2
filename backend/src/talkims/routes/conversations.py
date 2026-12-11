"""Call transcripts: the agent worker posts each line as it is said (it never touches
the database); the Talk tab reads the latest calls back."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from talkims.models.conversations import ConversationLine
from talkims.models.identity import Employee
from talkims.platform.database import get_db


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
