"""Who is speaking: voice samples per employee, and matching a new voice against them.

Familiarity, not authentication: a match lets the agent greet someone by name; it
never grants access. Model: WeSpeaker ResNet34 (256-number voiceprints) run on the CPU
by sherpa-onnx. Audio everywhere is 16 kHz mono 16-bit PCM.
"""

import io
import secrets
import urllib.request
import uuid
import wave
from datetime import datetime
from functools import lru_cache
from pathlib import Path

import numpy as np
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import Float, ForeignKey, LargeBinary, String, delete, func, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, Session, mapped_column

from talkims.identity.models import AuthSession, Employee, Organisation, Role, Site
from talkims.platform.database import Base, get_db, utcnow

RATE = 16000
MIN_SPEECH_S = 1.0  # less speech than this says too little about a voice
MAX_AUDIO_S = 90  # a reading passage is about a minute
MAX_SAMPLES = 5  # per person
THRESHOLD = 0.5  # a match needs at least this similarity…
GAP = 0.08  # …and must beat the next person by this much, otherwise no name
MODEL = Path(__file__).resolve().parents[2] / "models" / "speaker.onnx"
MODEL_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
    "speaker-recongition-models/wespeaker_en_voxceleb_resnet34.onnx"
)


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
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


# --- the model -------------------------------------------------------------------------


@lru_cache
def _extractor():
    import sherpa_onnx

    if not MODEL.exists():  # one-off 26 MB download
        MODEL.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(MODEL_URL, MODEL)
    return sherpa_onnx.SpeakerEmbeddingExtractor(
        sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(MODEL), num_threads=2)
    )


def speech_only(samples: np.ndarray, frame: int = RATE * 30 // 1000) -> np.ndarray:
    """Drop the pauses: silence describes the room, not the person."""
    n = len(samples) // frame
    if n == 0:
        return samples[:0]
    frames = samples[: n * frame].reshape(n, frame)
    loudness = np.sqrt((frames**2).mean(axis=1))
    floor = max(0.004, 3 * float(np.percentile(loudness, 10)))
    return frames[loudness > floor].reshape(-1)


def embed(pcm: bytes) -> tuple[np.ndarray, float]:
    """Voiceprint (unit vector) of 16 kHz PCM16 audio, and seconds of speech it used."""
    if len(pcm) > MAX_AUDIO_S * RATE * 2:
        raise HTTPException(413, f"Keep recordings under {MAX_AUDIO_S} seconds.")
    speech = speech_only(np.frombuffer(pcm[: len(pcm) // 2 * 2], np.int16) / 32768.0)
    seconds = len(speech) / RATE
    if seconds < MIN_SPEECH_S:
        raise HTTPException(422, f"Only {seconds:.1f} s of speech heard; say a full sentence.")
    stream = _extractor().create_stream()
    stream.accept_waveform(sample_rate=RATE, waveform=speech.astype(np.float32))
    stream.input_finished()
    vector = np.array(_extractor().compute(stream), dtype=np.float32)
    return vector / (np.linalg.norm(vector) or 1.0), seconds


# --- matching --------------------------------------------------------------------------


class Score(BaseModel):
    employee_id: uuid.UUID
    name: str
    role: str | None
    site: str | None
    organisation: str
    score: float  # cosine similarity with this person's closest sample
    sample_language: str  # language of that closest sample


class Identified(BaseModel):
    seconds: float
    ranking: list[Score]
    match: Score | None  # None: nobody clearly matches, so don't use a name


def rank(db: Session, vector: np.ndarray) -> list[Score]:
    best: dict[uuid.UUID, tuple[float, str]] = {}
    for emp_id, language, emb in db.execute(
        select(VoiceSample.employee_id, VoiceSample.language, VoiceSample.embedding)
    ):
        score = float(np.dot(vector, np.asarray(emb, dtype=np.float32)))
        if emp_id not in best or score > best[emp_id][0]:
            best[emp_id] = (score, language)
    people = {e.id: e for e in db.scalars(select(Employee).where(Employee.id.in_(list(best))))}
    scores = [
        Score(
            employee_id=e.id,
            name=e.name,
            role=", ".join(r.name for r in e.roles) or None,
            site=e.site.name if e.site else None,
            organisation=e.organisation.name,
            score=round(best[e.id][0], 3),
            sample_language=best[e.id][1],
        )
        for e in people.values()
        if e.active
    ]
    return sorted(scores, key=lambda s: s.score, reverse=True)


def decide(ranking: list[Score], threshold: float = THRESHOLD, gap: float = GAP) -> Score | None:
    if not ranking or ranking[0].score < threshold:
        return None
    if len(ranking) > 1 and ranking[0].score - ranking[1].score < gap:
        return None
    return ranking[0]


# --- HTTP ------------------------------------------------------------------------------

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
        "threshold": THRESHOLD,
        "gap": GAP,
        "max_samples": MAX_SAMPLES,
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
    if count >= MAX_SAMPLES:
        raise HTTPException(409, f"{MAX_SAMPLES} samples already: delete one to add another.")
    vector, seconds = embed(audio)
    s = VoiceSample(
        employee_id=employee_id,
        language=language,
        audio=audio,
        seconds=round(seconds, 1),
        embedding=vector.tolist(),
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
        w.setframerate(RATE)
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
    threshold: float = THRESHOLD,
    gap: float = GAP,
    db: Session = Depends(get_db),
) -> Identified:
    vector, seconds = embed(audio)
    ranking = rank(db, vector)
    return Identified(
        seconds=round(seconds, 1), ranking=ranking, match=decide(ranking, threshold, gap)
    )
