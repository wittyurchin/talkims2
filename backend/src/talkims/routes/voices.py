"""Voices tab: enrol voice samples per employee, and test who is speaking.

The agent worker calls /identify during a call. Familiarity, not authentication.
"""

import io
import secrets
import uuid
import wave
from datetime import datetime

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from talkims import voiceid
from talkims.models.identity import AuthSession, Employee, Organisation, Role, Site
from talkims.models.voices import VoiceSample
from talkims.platform.database import get_db

router = APIRouter(prefix="/api/voices", tags=["voices"])
PCM = Body(media_type="application/octet-stream")


class SampleOut(BaseModel):
    id: uuid.UUID
    language: str
    seconds: float
    created_at: datetime


class PersonOut(BaseModel):
    id: uuid.UUID
    name: str
    code: str
    role: str | None
    site: str | None
    samples: list[SampleOut]


class NewPerson(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    role_id: uuid.UUID | None = None
    site_id: uuid.UUID | None = None


def _person(db: Session, e: Employee) -> PersonOut:
    samples = db.scalars(
        select(VoiceSample).where(VoiceSample.employee_id == e.id).order_by(VoiceSample.created_at)
    )
    return PersonOut(
        id=e.id,
        name=e.name,
        code=e.code,
        role=", ".join(r.name for r in e.roles) or None,
        site=e.site.name if e.site else None,
        samples=[SampleOut.model_validate(s, from_attributes=True) for s in samples],
    )


@router.get("")
def overview(db: Session = Depends(get_db)) -> dict:
    """People with their samples, plus the roles and sites a new person can have."""
    people = db.scalars(select(Employee).where(Employee.active).order_by(Employee.name))
    return {
        "people": [_person(db, e) for e in people],
        "roles": [{"id": r.id, "name": r.name} for r in db.scalars(select(Role))],
        "sites": [{"id": s.id, "name": s.name} for s in db.scalars(select(Site))],
        "threshold": voiceid.THRESHOLD,
        "gap": voiceid.GAP,
        "max_samples": voiceid.MAX_SAMPLES,
    }


@router.post("/people")
def add_person(body: NewPerson, db: Session = Depends(get_db)) -> PersonOut:
    org = db.scalar(select(Organisation))
    if org is None:
        raise HTTPException(409, "Seed the organisation first.")
    e = Employee(
        tenant_id=org.id,
        code=f"NEW-{secrets.token_hex(2).upper()}",
        name=" ".join(body.name.split()),
        site_id=body.site_id,
        roles=[db.get(Role, body.role_id)] if body.role_id else [],
    )
    db.add(e)
    db.commit()
    return _person(db, e)


@router.delete("/people/{employee_id}", status_code=204)
def delete_person(employee_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    """Remove a person for good: their voice samples and sign-in sessions go too.
    Their call transcripts stay, without the name."""
    if e := db.get(Employee, employee_id):
        db.execute(delete(AuthSession).where(AuthSession.employee_id == e.id))
        db.delete(e)  # samples cascade; role assignments are removed with it
        db.commit()
    return Response(status_code=204)


@router.post("/people/{employee_id}/samples")
def add_sample(
    employee_id: uuid.UUID,
    language: str = Query(max_length=32),  # required: which language the sample is in
    audio: bytes = PCM,
    db: Session = Depends(get_db),
) -> SampleOut:
    if not (language := language.strip()):
        raise HTTPException(422, "Choose the language spoken in the sample.")
    if db.get(Employee, employee_id) is None:
        raise HTTPException(404, "No such person.")
    count = db.scalar(
        select(func.count()).select_from(VoiceSample).where(VoiceSample.employee_id == employee_id)
    )
    if count >= voiceid.MAX_SAMPLES:
        raise HTTPException(
            409, f"{voiceid.MAX_SAMPLES} samples already: delete one to add another."
        )
    vector, seconds = voiceid.embed(audio)
    s = VoiceSample(
        employee_id=employee_id,
        language=language,
        audio=audio,
        seconds=round(seconds, 1),
        embedding=vector.tolist(),
        model=voiceid.model_id(),
    )
    db.add(s)
    db.commit()
    return SampleOut.model_validate(s, from_attributes=True)


@router.get("/samples/{sample_id}/audio")
def sample_audio(sample_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    s = db.get(VoiceSample, sample_id)
    if s is None:
        raise HTTPException(404, "No such sample.")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(voiceid.RATE)
        w.writeframes(s.audio)
    return Response(buf.getvalue(), media_type="audio/wav")


@router.delete("/samples/{sample_id}", status_code=204)
def delete_sample(sample_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    if s := db.get(VoiceSample, sample_id):
        db.delete(s)
        db.commit()
    return Response(status_code=204)


@router.post("/identify")
def identify(
    audio: bytes = PCM,
    threshold: float = voiceid.THRESHOLD,
    gap: float = voiceid.GAP,
    current: uuid.UUID | None = None,  # who the call last recognised: stays while still likely
    db: Session = Depends(get_db),
) -> voiceid.Identified:
    vector, seconds = voiceid.embed(audio)
    ranking = voiceid.rank(db, vector)
    match = voiceid.decide(ranking, threshold, gap, current)
    return voiceid.Identified(seconds=round(seconds, 1), ranking=ranking, match=match)
