"""Each agent speaks in its own voice, or the one picked on the Talk page, in the language
of the reply, across handoffs."""

import asyncio
from types import SimpleNamespace

from livekit.agents import Agent
from livekit.plugins.sarvam.models import BULBUL_V4_FLASH_SPEAKERS

from talkims import agent_voices
from talkims.agents.hr import HRAgent
from talkims.agents.inventory import InventoryAgent
from talkims.agents.primary import Call, PrimaryAgent, VoiceAgent


def test_each_agent_has_its_own_valid_voice():
    for voices in agent_voices.DEFAULTS.values():
        assert set(voices) >= {"en-IN", "hi-IN"}
        assert all(s in BULBUL_V4_FLASH_SPEAKERS for s in voices.values())
    people = {agent_voices.default_person(a) for a in agent_voices.DEFAULTS}
    assert len(people) == len(agent_voices.DEFAULTS)


def test_a_picked_person_speaks_each_language_in_their_own_voice():
    speak = agent_voices.speaker
    assert speak("hr", "en-IN", "ritu").startswith("ritu_en_")
    assert speak("hr", "hi-IN", "ritu") == "ritu_hi_conversation"
    assert speak("hr", "od-IN", "ritu").startswith("ritu_en_")  # no Odia voice: English
    assert speak("hr", "en-IN", "kabir") == "kabir_hi_conversational"  # Hindi only
    assert speak("hr", "en-IN", "nobody") == "shalini_en_companion"  # unknown: default
    assert agent_voices.valid({"hr": "ritu", "boss": "ritu", "primary": "x"}) == {"hr": "ritu"}
    assert agent_voices.valid("ritu") == {}


def test_voice_follows_the_agent_the_pick_and_the_language(monkeypatch):
    tts = SimpleNamespace(set=[])
    tts.update_options = lambda **kw: tts.set.append((kw["target_language_code"], kw["speaker"]))
    monkeypatch.setattr(VoiceAgent, "session", property(lambda self: SimpleNamespace(tts=tts)))

    async def no_audio(self, text, model_settings):
        async for _ in text:
            pass
        yield b""

    monkeypatch.setattr(Agent.default, "tts_node", no_audio)

    async def speak(agent, reply):
        async def text():
            yield reply

        async for _ in agent.tts_node(text(), None):
            pass
        return tts.set[-1]

    call = Call()
    for agent, reply, expected in [
        (PrimaryAgent, "Hello, this is TalkIMS.", ("en-IN", "simran_en_conversation")),
        (InventoryAgent, "We have 420 bags at Pune.", ("en-IN", "shubh_en_numbers")),
        (InventoryAgent, "Pune में cement के 420 bags हैं।", ("hi-IN", "shubh_hi_customer")),
        (HRAgent, "आपके पास 8 casual leave बची हैं।", ("hi-IN", "shalini_hi_companion")),
        (PrimaryAgent, "Anything else?", ("en-IN", "simran_en_conversation")),
    ]:
        assert asyncio.run(speak(agent(call), reply)) == expected

    call.picks = {"hr": "ritu"}  # saved on the Talk page mid-call
    assert asyncio.run(speak(HRAgent(call), "Done.")) == ("en-IN", "ritu_en_edtech")
    assert asyncio.run(speak(PrimaryAgent(call), "Hi.")) == ("en-IN", "simran_en_conversation")
