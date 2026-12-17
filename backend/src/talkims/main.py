"""TalkIMS API process (FastAPI): builds the app from the routers in talkims/routes.

Run: uvicorn talkims.main:app --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from talkims.identity.service import AuthError
from talkims.platform.config import get_api_settings
from talkims.routes import (
    agent_voices,
    checklist,
    conversations,
    health,
    identity,
    manuals,
    people,
    setup,
    voice_session,
    voices,
)

logger = logging.getLogger("talkims.api")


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
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=[
            "Content-Type",
            "X-TalkIMS-Access-Code",
            "Authorization",
            "X-TalkIMS-Client",
        ],
    )
    for routes in (
        health,
        voice_session,
        agent_voices,
        identity,
        people,
        setup,
        voices,
        conversations,
        checklist,
        manuals,
    ):
        app.include_router(routes.router)

    @app.exception_handler(AuthError)
    def _auth_error(_: Request, e: AuthError) -> JSONResponse:
        return JSONResponse({"detail": e.detail}, status_code=e.status)

    return app


app = create_app()
