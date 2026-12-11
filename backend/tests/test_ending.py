"""Ending calls: end_call tool on the agent, check-in then hang-up on silence."""

import asyncio
from types import SimpleNamespace

import pytest

from talkims.agents import ending


class FakeHandle:
    def __init__(self, interrupted: bool) -> None:
        self.interrupted = interrupted

    def __await__(self):
        return asyncio.sleep(0).__await__()


class FakeSession:
    """Like LiveKit: stays "away" after the agent speaks; only the caller's sound changes it."""

    def __init__(self, interrupt_goodbye: bool = False) -> None:
        self.listeners = {}
        self.replies: list[str] = []
        self.shut_down = False
        self.interrupt_goodbye = interrupt_goodbye
        self.user_state = "listening"

    def on(self, event, callback):
        self.listeners[event] = callback

    def generate_reply(self, *, instructions, allow_interruptions):
        self.replies.append(instructions)
        return FakeHandle(self.interrupt_goodbye and instructions == ending.GOODBYE)

    def shutdown(self):
        self.shut_down = True

    async def state(self, new_state, wait=0.01):
        self.user_state = new_state
        self.listeners["user_state_changed"](SimpleNamespace(new_state=new_state))
        await asyncio.sleep(wait)  # let the watcher's task run

    async def says(self, text, wait=0.01):
        self.listeners["user_input_transcribed"](SimpleNamespace(is_final=True, transcript=text))
        await asyncio.sleep(wait)


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(ending, "SILENCE_SECONDS", 0.05)
    monkeypatch.setattr(ending, "REPLY_GRACE_SECONDS", 0.05)
    ended = []

    async def mark(reason):
        ended.append(reason)

    monkeypatch.setattr(ending, "mark_call_ended", mark)
    return ended


def test_silence_checks_in_then_hangs_up(fast):
    async def run():
        s = FakeSession()
        ending.SilenceWatch(s)
        await s.state("away")
        assert s.replies == [ending.CHECK_IN] and not s.shut_down
        await asyncio.sleep(0.1)  # still away, no event at all (as in LiveKit)
        assert s.replies == [ending.CHECK_IN, ending.GOODBYE] and s.shut_down
        assert fast == ["silence"]  # marked as intended before hanging up

    asyncio.run(run())


def test_a_sound_without_words_does_not_cancel_the_hang_up(fast):
    async def run():
        s = FakeSession()
        ending.SilenceWatch(s)
        await s.state("away")
        await s.state("speaking")  # a breath, or the tail of the agent's own voice
        await s.state("listening")
        await s.state("away")  # LiveKit's timer fires again meanwhile: no second check-in
        await asyncio.sleep(0.1)
        assert s.replies == [ending.CHECK_IN, ending.GOODBYE] and s.shut_down

    asyncio.run(run())


def test_words_after_the_check_in_keep_the_call(fast):
    async def run():
        s = FakeSession()
        ending.SilenceWatch(s)
        await s.state("away")
        await s.says("हाँ, बोलिए", wait=0.1)
        assert s.replies == [ending.CHECK_IN] and not s.shut_down
        await s.state("away")  # a later silence starts over with a check-in
        assert s.replies == [ending.CHECK_IN, ending.CHECK_IN]

    asyncio.run(run())


def test_talking_over_the_goodbye_keeps_the_call(fast):
    async def run():
        s = FakeSession(interrupt_goodbye=True)
        ending.SilenceWatch(s)
        await s.state("away", wait=0.07)  # check-in, then the goodbye (interrupted)
        await s.says("रुको")
        await asyncio.sleep(0.1)
        assert ending.GOODBYE in s.replies and not s.shut_down

    asyncio.run(run())


def test_goodbye_cut_by_a_sound_without_words_still_hangs_up(fast):
    async def run():
        s = FakeSession(interrupt_goodbye=True)
        ending.SilenceWatch(s)
        await s.state("away", wait=0.2)
        assert s.shut_down

    asyncio.run(run())


def test_agent_can_end_the_call_and_asks_when_unsure():
    from talkims.agents.primary import PrimaryAgent

    tool = next(t for t in PrimaryAgent().tools if getattr(t, "id", "") == "end_call")
    description = tool.tools[0].info.description
    assert "हो गया भाई बस कर" in description
    assert "ask whether they want to end the call" in description
