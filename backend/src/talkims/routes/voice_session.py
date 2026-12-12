"""POST /api/voice/session: a short-lived LiveKit room token with agent dispatch."""

import hmac
import logging
import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel

from talkims import agent_voices
from talkims.identity.room_tokens import issue_anonymous_room_grant
from talkims.platform.config import ApiSettings, get_api_settings

logger = logging.getLogger("talkims.api")
router = APIRouter()


class VoiceSessionRequest(BaseModel):
    agent_voices: dict[str, str] = {}  # the Talk page's voice picks: {agent: person}


class VoiceSessionResponse(BaseModel):
    server_url: str
    room_name: str
    participant_identity: str
    participant_token: str
    expires_in_seconds: int
    authenticated: bool = False  # P1: always anonymous; PIN auth arrives in P2


class _RateLimiter:
    """Tiny in-memory sliding-window limiter for the token endpoint (single API process)."""

    def __init__(self, max_requests: int, window_seconds: float) -> None:
        self._max = max_requests
        self._window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        hits = self._hits[key]
        while hits and now - hits[0] > self._window:
            hits.popleft()
        if len(hits) >= self._max:
            return False
        hits.append(now)
        return True


_token_limiter = _RateLimiter(max_requests=10, window_seconds=60)


@router.post("/api/voice/session", response_model=VoiceSessionResponse)
def create_voice_session(
    request: Request,
    body: VoiceSessionRequest | None = None,
    settings: ApiSettings = Depends(get_api_settings),
    x_talkims_access_code: str | None = Header(default=None),
) -> VoiceSessionResponse:
    client = request.client.host if request.client else "unknown"
    if not _token_limiter.allow(client):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Too many session requests. Wait a minute."
        )
    expected = settings.talkims_access_code
    if expected is not None:
        supplied = (x_talkims_access_code or "").encode()
        if not hmac.compare_digest(supplied, expected.get_secret_value().encode()):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Access code required.")

    picks = agent_voices.valid((body or VoiceSessionRequest()).agent_voices)
    grant = issue_anonymous_room_grant(settings, picks)
    logger.info(
        "issued anonymous voice session room=%s identity=%s client=%s",
        grant.room_name,
        grant.participant_identity,
        client,
    )
    return VoiceSessionResponse(
        server_url=grant.server_url,
        room_name=grant.room_name,
        participant_identity=grant.participant_identity,
        participant_token=grant.participant_token,
        expires_in_seconds=grant.expires_in_seconds,
    )
