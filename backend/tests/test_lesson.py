"""The spoken lesson: Maya teaches by having the employee do each thing once, and nothing
in it is routed to a specialist or reaches a business system."""

import asyncio
from unittest import mock

import pytest
from livekit.agents import AgentSession, llm
from test_inventory import ENV, spoken

from talkims.agents import lesson, primary
from talkims.agents.providers import build_llm
from talkims.platform.config import get_worker_settings


def test_the_lesson_goes_step_by_step_and_ends():
    maya = primary.PrimaryAgent()
    assert "step 1 of 4" in asyncio.run(maya.start_lesson())
    for step in (2, 3, 4):
        assert f"step {step} of 4" in asyncio.run(maya.lesson_step_done())
    assert "everything is real" in asyncio.run(maya.lesson_step_done())
    assert maya.call.lesson is None

    asyncio.run(maya.start_lesson())
    asyncio.run(maya.stop_lesson())
    assert maya.call.lesson is None


def test_a_turn_of_the_lesson_is_not_routed():
    maya = primary.PrimaryAgent()
    maya.call.lesson = 1
    ctx = llm.ChatContext()
    message = llm.ChatMessage(role="user", content=["Order 10 kraft reels"])
    with (
        mock.patch.object(primary.VoiceAgent, "_route") as route,
        mock.patch.object(primary.VoiceAgent, "_recognise", mock.AsyncMock()),
    ):
        asyncio.run(maya.on_user_turn_completed(ctx, message))
    route.assert_not_called()  # Ravi never takes the turn, so no request can be raised
    assert ctx.items[-1].text_content == lesson.step_note(1)


@pytest.mark.skipif(not ENV.get("GOOGLE_API_KEY"), reason="needs GOOGLE_API_KEY in .env")
def test_maya_teaches_the_lesson(monkeypatch):
    """With the real LLM and router: asked in Hinglish, the whole lesson, then real work."""
    for key in ("GOOGLE_API_KEY", "SARVAM_API_KEY", "TALKIMS_LLM_PROVIDER", "TALKIMS_LLM_MODEL"):
        if ENV.get(key):
            monkeypatch.setenv(key, ENV[key])
    get_worker_settings.cache_clear()
    room = mock.MagicMock()
    room.name = "test-room"
    room.local_participant.send_text = mock.AsyncMock()
    monkeypatch.setattr(primary, "get_job_context", lambda: mock.MagicMock(room=room))
    monkeypatch.setattr(primary.VoiceAgent, "_post", mock.AsyncMock(return_value=None))
    call = primary.Call()

    async def conversation():
        async with AgentSession(llm=build_llm(get_worker_settings())) as session:
            await session.start(primary.PrimaryAgent(call))
            turns = []
            for text in [
                "Mujhe sikhao yeh kaise use karte hain.",
                "Kraft reel kitna hai stock mein?",
                "Das kraft reel mangwa do.",
                "Haan, kar do.",
                "Nahi, yeh galat hai.",
                "Haan, samajh gaya.",
            ]:
                turns.append((*await spoken(session, text), call.lesson))
            return turns

    start, ask, request, yes, no, pin = asyncio.run(conversation())
    assert start[0] == ["start_lesson"] and start[2] == 0, start
    assert ask[0] == ["lesson_step_done"] and ask[2] == 1, ask
    assert request[0] == [] and "10" in request[1], request  # read back, nothing raised
    assert yes[0] == ["lesson_step_done"] and "50" in yes[1], yes  # the wrong one, on purpose
    assert no[0] == ["lesson_step_done"] and "PIN" in no[1].upper(), no
    assert pin[0] == ["lesson_step_done"] and pin[2] is None, pin
