"""Ending a call: when the caller says they are done, or when they go silent.

- Saying goodbye (in any language or slang) is understood by the LLM, which then calls
  LiveKit's built-in end_call tool. Nothing here lists phrases.
- Silence uses LiveKit's own "away" state (no one has spoken for SILENCE_SECONDS): the
  agent checks in, and if the caller says nothing for another SILENCE_SECONDS it says
  goodbye and hangs up. Only real words (a final transcript) count as the caller being
  back: a breath or the tail of the agent's own voice must not cancel the hang-up.
- Before hanging up, the agent marks the call as ended on purpose (participant attribute
  CALL_ENDED), so the web app shows "Conversation ended" rather than an error.
"""

from __future__ import annotations

import asyncio
import logging

from livekit.agents import AgentSession, get_job_context
from livekit.agents.beta import EndCallTool
from livekit.agents.llm import Toolset
from livekit.agents.voice.events import UserInputTranscribedEvent, UserStateChangedEvent

logger = logging.getLogger("talkims.ending")

SILENCE_SECONDS = 15.0  # passed to AgentSession(user_away_timeout=...)
REPLY_GRACE_SECONDS = 2.0  # after talking over the goodbye, words must follow this soon
CALL_ENDED = "talkims.call_ended"  # agent attribute the web app reads

END_CALL_RULES = """\
The caller may say they are done in any language or slang, for example "bye", "that's all", \
"bas, thank you", "हो गया भाई बस कर". Judge the meaning, not the words.
If you are not sure they want to end the call (for example "bas" or "stop" can mean only \
"stop this answer"), do not call this tool: ask whether they want to end the call, and \
call it only after they confirm."""

CHECK_IN = (
    "The caller has been silent for a while. In the language of the conversation, ask "
    "briefly whether they are still there. One short sentence."
)
GOODBYE = (
    "The caller is still silent, so the call is ending. In the language of the "
    "conversation, say a short goodbye and that they can tap Start to talk again. "
    "One short sentence."
)


async def mark_call_ended(reason: str) -> None:
    """Tell the web app this hang-up is intended (it otherwise looks like a failure)."""
    await get_job_context().room.local_participant.set_attributes({CALL_ENDED: reason})


async def _on_end_call(_: Toolset.ToolCalledEvent) -> None:
    await mark_call_ended("goodbye")


def end_call_tool() -> EndCallTool:
    return EndCallTool(
        extra_description=END_CALL_RULES,
        end_instructions="Say a short, warm goodbye in the language the caller is using.",
        delete_room=False,  # the session already deletes the room when it closes
        # Listed on every request, on_enter too: a tool list that changes between requests
        # misses the prompt cache. (The greeting is session.say, not the LLM.)
        ignore_on_enter=False,
        on_tool_called=_on_end_call,
    )


class SilenceWatch:
    """Check in after a silence; if no words follow, say goodbye and hang up.

    LiveKit marks the caller "away" after SILENCE_SECONDS of mutual silence, but it only
    leaves "away" when the caller makes a sound: the agent speaking does not restart its
    timer. So after the check-in this waits for words itself.
    """

    def __init__(self, session: AgentSession) -> None:
        self._session = session
        self._task: asyncio.Task[None] | None = None
        self._heard = asyncio.Event()  # set by every final transcript with words
        session.on("user_state_changed", self._on_user_state)
        session.on("user_input_transcribed", self._on_transcript)

    def _on_transcript(self, ev: UserInputTranscribedEvent) -> None:
        if ev.is_final and ev.transcript.strip():
            self._heard.set()

    def _on_user_state(self, ev: UserStateChangedEvent) -> None:
        if ev.new_state == "away" and (self._task is None or self._task.done()):
            self._task = asyncio.create_task(self._on_silence())

    async def _words_within(self, seconds: float) -> bool:
        try:
            await asyncio.wait_for(self._heard.wait(), seconds)
            return True
        except TimeoutError:
            return False

    async def _on_silence(self) -> None:
        logger.info("caller silent for %.0f s: checking in", SILENCE_SECONDS)
        self._heard.clear()
        await self._session.generate_reply(instructions=CHECK_IN, allow_interruptions=True)
        if await self._words_within(SILENCE_SECONDS):
            return  # they answered
        logger.info("caller still silent: ending the call")
        goodbye = self._session.generate_reply(instructions=GOODBYE, allow_interruptions=True)
        await goodbye
        if goodbye.interrupted and await self._words_within(REPLY_GRACE_SECONDS):
            return  # they spoke over the goodbye: keep going
        await mark_call_ended("silence")
        self._session.shutdown()
