"""Who is speaking: voice samples per employee, and matching a new voice against them.

Familiarity, not authentication: a match lets the agent greet someone by name; it
never grants access. Model: WeSpeaker ResNet34 (256-number voiceprints) run on the CPU
by sherpa-onnx. Audio everywhere is 16 kHz mono 16-bit PCM. HTTP: routes/voices.py.
"""

import urllib.request
import uuid
from functools import lru_cache
from pathlib import Path

import numpy as np
from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from talkims.models.identity import Employee
from talkims.models.voices import VoiceSample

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
