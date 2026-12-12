"""GET /api/agent-voices: the voices the Talk page's voice picker offers for each agent."""

from fastapi import APIRouter

from talkims import agent_voices, colleagues

router = APIRouter()


@router.get("/api/agent-voices")
def list_agent_voices() -> dict:
    """{agents: {agent: default person}, names: {agent: colleague name},
    people: {person: [languages]}}."""
    return {
        "agents": {agent: agent_voices.default_person(agent) for agent in agent_voices.DEFAULTS},
        "names": {agent: colleagues.name(agent) for agent in agent_voices.DEFAULTS},
        "people": agent_voices.people(),
    }
