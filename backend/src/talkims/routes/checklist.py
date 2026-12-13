"""The Tests tab: the questions live in the web app (tests/questions.ts); this keeps which
of them the team ticked as checked and working, so everyone sees the same ticks."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from talkims.models.checklist import CheckedQuestion
from talkims.platform.database import get_db


class Tick(BaseModel):
    key: str = Field(min_length=1, max_length=64)
    working: bool


router = APIRouter(prefix="/api/checklist", tags=["checklist"])


@router.get("")
def checked(db: Session = Depends(get_db)) -> list[str]:
    return list(db.scalars(select(CheckedQuestion.key)))


@router.post("", status_code=204)
def tick(body: Tick, db: Session = Depends(get_db)) -> None:
    row = db.get(CheckedQuestion, body.key)
    if body.working and row is None:
        db.add(CheckedQuestion(key=body.key))
    elif not body.working and row is not None:
        db.delete(row)
    db.commit()
