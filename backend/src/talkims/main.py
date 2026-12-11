"""TalkIMS API process (FastAPI).

P1 endpoints:
- GET  /api/health          liveness + non-secret configuration summary
- POST /api/voice/session   issue a short-lived LiveKit room token with agent dispatch

Run: uvicorn talkims.main:app --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import hmac
import logging
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from talkims import conversations, inventory, voiceid
from talkims.identity.api import install as install_identity
from talkims.identity.room_tokens import issue_anonymous_room_grant
from talkims.platform.config import ApiSettings, get_api_settings

logger = logging.getLogger("talkims.api")


class VoiceSessionResponse(BaseModel):
    server_url: str
    room_name: str
    participant_identity: str
    participant_token: str
    expires_in_seconds: int
    authenticated: bool = False  # P1: always anonymous; PIN auth arrives in P2


class HealthResponse(BaseModel):
    status: str
    livekit_url: str
    agent_name: str
    access_code_required: bool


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


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_api_settings()  # fail fast on invalid configuration
    logging.basicConfig(level=settings.talkims_log_level.upper())
    logger.info(
        "TalkIMS API starting: livekit_url=%s agent_name=%s access_code=%s",
        settings.livekit_url,
        settings.talkims_agent_name,
        "on" if settings.talkims_access_code else "off",
    )
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="TalkIMS API", version="0.1.0-p1", lifespan=lifespan)
    settings = get_api_settings()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.talkims_cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=[
            "Content-Type",
            "X-TalkIMS-Access-Code",
            "Authorization",
            "X-TalkIMS-Client",
        ],
    )
    install_identity(app)  # /api/identity/*
    app.include_router(voiceid.router)  # /api/voices/*
    app.include_router(conversations.router)  # /api/conversations
    app.include_router(inventory.router)  # /api/inventory

    @app.get("/api/health", response_model=HealthResponse)
    def health(settings: ApiSettings = Depends(get_api_settings)) -> HealthResponse:
        return HealthResponse(
            status="ok",
            livekit_url=settings.livekit_url,
            agent_name=settings.talkims_agent_name,
            access_code_required=settings.talkims_access_code is not None,
        )

    @app.post("/api/voice/session", response_model=VoiceSessionResponse)
    def create_voice_session(
        request: Request,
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

        grant = issue_anonymous_room_grant(settings)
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

    return app


app = create_app()
