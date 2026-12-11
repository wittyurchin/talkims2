"""Call transcripts: the agent worker posts each line as it is said (it never touches
the database); the Talk tab reads the latest calls back, and the agents read an
employee's earlier calls back as memory."""

import re
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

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


# --- memory: what TalkIMS remembers of one recognised employee ------------------------
# Only by the recognised employee_id (never by a name said), and only that employee's own
# lines, so two people's calls never mix. Only what was said: statuses come from the
# Inventory and HR colleagues' tools, which read InvenTree and Horilla live.

IST = ZoneInfo("Asia/Kolkata")
PIN = re.compile(r"(?:\d[\s-]?){5,}\d")  # a PIN said aloud in an earlier call: never repeated


def _words(text: str) -> set[str]:
    return {w.removesuffix("s") for w in re.findall(r"[^\W_]+", text.lower()) if len(w) > 1}


SKIP = _words(
    "what did we discuss discussed talk talked about the my last time earlier previous call "
    "conversation that this and was were i you me us"
)  # words of the question, not of the topic


def _day(at: datetime) -> str:
    return at.astimezone(IST).strftime("%A %d %B")


def _earlier_lines(db: Session, employee_id: uuid.UUID, room: str | None) -> list:
    """This employee's lines from earlier calls, oldest first (the last 400)."""
    query = select(ConversationLine).where(ConversationLine.employee_id == employee_id)
    if room:
        query = query.where(ConversationLine.room != room)
    newest = db.scalars(query.order_by(ConversationLine.spoken_at.desc()).limit(400)).all()
    return newest[::-1]


def _said(lines) -> list[dict]:
    return [{"role": x.role, "text": PIN.sub("(number withheld)", x.text)[:200]} for x in lines]


@router.get("/memory")
def memory(
    employee_id: uuid.UUID, room: str | None = None, db: Session = Depends(get_db)
) -> dict | None:
    """For a new call: the employee's last earlier call (its last lines), or None."""
    lines = _earlier_lines(db, employee_id, room)
    last = [x for x in lines if x.room == lines[-1].room][-8:] if lines else []
    return {"day": _day(last[0].spoken_at), "lines": _said(last)} if last else None


@router.get("/search")
def search(
    employee_id: uuid.UUID,
    topic: str = "",
    room: str | None = None,
    db: Session = Depends(get_db),
) -> list[dict]:
    """Earlier calls of this employee that mention the topic's words, newest first (at
    most 3): each matching line with the line before and after it. No topic words: the
    last earlier call."""
    lines = _earlier_lines(db, employee_id, room)
    words = _words(topic) - SKIP
    calls: dict[str, list[int]] = {}
    for i, x in enumerate(lines):
        if not words or words & _words(x.text):
            calls.setdefault(x.room, []).append(i)
    found = []
    for room_, hits in reversed(calls.items()):
        if not words:  # the last call only
            hits = hits[-8:]
        keep = sorted({j for i in hits for j in (i - 1, i, i + 1) if 0 <= j < len(lines)})
        same = [lines[j] for j in keep if lines[j].room == room_][:9]
        found.append({"day": _day(same[0].spoken_at), "lines": _said(same)})
        if len(found) == (1 if not words else 3):
            break
    return found
