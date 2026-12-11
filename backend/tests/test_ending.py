"""Ending calls: end_call tool on the agent, check-in then hang-up on silence."""

import asyncio
from types import SimpleNamespace

from talkims.agents import ending


class FakeHandle:
    def __init__(self, interrupted: bool) -> None:
        self.interrupted = interrupted

    def __await__(self):
        return asyncio.sleep(0).__await__()


class FakeSession:
    def __init__(self, interrupt_goodbye: bool = False) -> None:
        self.listeners = {}
        self.replies: list[str] = []
        self.shut_down = False
        self.interrupt_goodbye = interrupt_goodbye

    def on(self, event, callback):
        self.listeners[event] = callback

    def generate_reply(self, *, instructions, allow_interruptions):
        self.replies.append(instructions)
        return FakeHandle(self.interrupt_goodbye and instructions == ending.GOODBYE)

    def shutdown(self):
        self.shut_down = True

    async def state(self, new_state):
        self.listeners["user_state_changed"](SimpleNamespace(new_state=new_state))
        await asyncio.sleep(0.01)  # let the watcher's task run


def test_silence_checks_in_then_hangs_up():
    async def run():
        s = FakeSession()
        ending.SilenceWatch(s)
        await s.state("away")
        assert s.replies == [ending.CHECK_IN] and not s.shut_down
        await s.state("listening")  # agent spoke the check-in
        await s.state("away")
        assert s.replies == [ending.CHECK_IN, ending.GOODBYE] and s.shut_down

    asyncio.run(run())


def test_speech_after_check_in_starts_over():
    async def run():
        s = FakeSession()
        ending.SilenceWatch(s)
        await s.state("away")
        await s.state("speaking")  # they answered
        await s.state("away")
        assert s.replies == [ending.CHECK_IN, ending.CHECK_IN] and not s.shut_down

    asyncio.run(run())


def test_speaking_over_the_goodbye_keeps_the_call():
    async def run():
        s = FakeSession(interrupt_goodbye=True)
        ending.SilenceWatch(s)
        await s.state("away")
        await s.state("away")
        assert not s.shut_down

    asyncio.run(run())


def test_agent_can_end_the_call_and_asks_when_unsure():
    from talkims.agents.primary import PrimaryAgent

    tool = next(t for t in PrimaryAgent().tools if getattr(t, "id", "") == "end_call")
    description = tool.tools[0].info.description
    assert "हो गया भाई बस कर" in description
    assert "ask whether they want to end the call" in description
