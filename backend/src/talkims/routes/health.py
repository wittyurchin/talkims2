"""GET /api/health: liveness plus a non-secret configuration summary."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from talkims.platform.config import ApiSettings, get_api_settings

router = APIRouter()


class HealthResponse(BaseModel):
    status: str
    livekit_url: str
    agent_name: str
    access_code_required: bool


@router.get("/api/health", response_model=HealthResponse)
def health(settings: ApiSettings = Depends(get_api_settings)) -> HealthResponse:
    return HealthResponse(
        status="ok",
        livekit_url=settings.livekit_url,
        agent_name=settings.talkims_agent_name,
        access_code_required=settings.talkims_access_code is not None,
    )
