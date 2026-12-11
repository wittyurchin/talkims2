"""Ending a call: when the caller says they are done, or when they go silent.

- Saying goodbye (in any language or slang) is understood by the LLM, which then calls
  LiveKit's built-in end_call tool. Nothing here lists phrases.
- Silence uses LiveKit's own "away" state (no one has spoken for SILENCE_SECONDS): the
  first time the agent checks in, the second time in a row it says goodbye and hangs up.
  Any speech in between starts over.
"""

from __future__ import annotations

import asyncio
import logging

from livekit.agents import AgentSession
from livekit.agents.beta import EndCallTool
from livekit.agents.voice.events import UserStateChangedEvent

logger = logging.getLogger("talkims.ending")

SILENCE_SECONDS = 15.0  # passed to AgentSession(user_away_timeout=...)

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


def end_call_tool() -> EndCallTool:
    return EndCallTool(
        extra_description=END_CALL_RULES,
        end_instructions="Say a short, warm goodbye in the language the caller is using.",
        delete_room=False,  # the session already deletes the room when it closes
        ignore_on_enter=True,  # never hang up while greeting
    )


class SilenceWatch:
    """Check in after the first silence; hang up after a second one in a row."""

    def __init__(self, session: AgentSession) -> None:
        self._session = session
        self._checked_in = False
        self._task: asyncio.Task[None] | None = None
        session.on("user_state_changed", self._on_user_state)

    def _on_user_state(self, ev: UserStateChangedEvent) -> None:
        if ev.new_state == "speaking":
            self._checked_in = False  # they're back: start over
        elif ev.new_state == "away" and (self._task is None or self._task.done()):
            self._task = asyncio.create_task(self._on_silence())

    async def _on_silence(self) -> None:
        if not self._checked_in:
            logger.info("caller silent for %.0f s: checking in", SILENCE_SECONDS)
            self._checked_in = True
            self._session.generate_reply(instructions=CHECK_IN, allow_interruptions=True)
            return
        logger.info("caller still silent: ending the call")
        handle = self._session.generate_reply(instructions=GOODBYE, allow_interruptions=True)
        await handle
        if handle.interrupted:  # they spoke during the goodbye: keep going
            self._checked_in = False
            return
        self._session.shutdown()
