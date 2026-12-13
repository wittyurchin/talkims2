"""GET /api/agent-voices: the voices the Talk page's voice picker offers for each agent."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from talkims import agent_voices, colleagues
from talkims.platform.database import get_db
from talkims.routes.setup import names

router = APIRouter()


@router.get("/api/agent-voices")
def list_agent_voices(db: Session = Depends(get_db)) -> dict:
    """{agents: {agent: default person}, names: {agent: colleague name},
    people: {person: [languages]}}."""
    team = colleagues.colleagues(names(db))  # as named on the Setup page
    return {
        "agents": {agent: agent_voices.default_person(agent) for agent in agent_voices.DEFAULTS},
        "names": {agent: team[agent]["name"] for agent in agent_voices.DEFAULTS},
        "people": agent_voices.people(),
    }
