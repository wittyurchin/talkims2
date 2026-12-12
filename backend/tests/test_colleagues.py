"""Named AI colleagues: who an utterance speaks to, and the handoff it makes."""

import asyncio
from unittest import mock

import pytest
from livekit.agents import StopResponse, llm

from talkims import agent_voices, colleagues

ADDRESSED = [
    # names
    ("Shruti, how many leaves do I have?", "hr"),
    ("Ravi, check cement stock.", "inventory"),
    ("Maya, help me.", "primary"),
    ("Shruti how many leaves do I have", "hr"),  # no comma from speech-to-text
    ("Hi Ravi, how much cement at Pune?", "inventory"),
    ("Okay, Ravi, and Bangalore?", "inventory"),
    ("Shruthi ji, meri leave kitni hai?", "hr"),  # misheard spelling, honorific
    ("How many leaves do I have, Shruti?", "hr"),  # at the end
    ("Ravi?", "inventory"),
    # titles
    ("HR, apply for leave.", "hr"),
    ("Inventory, check Pune stock.", "inventory"),
    ("Hey HR I want to apply for leave", "hr"),
    ("Human resources: my leave balance?", "hr"),
    # Hindi, Hinglish, Odia
    ("श्रुति, मेरी कितनी छुट्टियाँ बची हैं?", "hr"),
    ("रवि, पुणे में कितना cement है?", "inventory"),
    ("नमस्ते माया, आप क्या कर सकती हो?", "primary"),
    ("Shruti meri casual leave kitni bachi hai", "hr"),
    ("ଶ୍ରୁତି, ମୋର କେତେ ଛୁଟି ଅଛି?", "hr"),
    # mentions, not addressing: existing routing
    ("Ravi told me to apply for leave.", None),
    ("रवि ने कहा था कि छुट्टी ले लो", None),
    ("I spoke to Ravi about it", None),
    ("Ravi Kumar ki leave kitni hai?", None),  # the demo employee
    ("Ravi here, how much cement is left?", None),  # introducing himself
    ("रविवार को छुट्टी चाहिए", None),  # Sunday, not Ravi
    ("Inventory report dikhao", None),  # a title as a plain word
    # no name at all
    ("How many leaves do I have?", None),
    ("What's our stock?", None),
    ("Ravi, Shruti, are you there?", "inventory"),  # first name spoken to
    ("Shruti, tell Ravi, Maya", None),  # spoken to two: ambiguous
]


@pytest.mark.parametrize(("text", "agent"), ADDRESSED)
def test_addressed(text, agent):
    assert colleagues.addressed(text) == agent


def test_renamed_colleague_and_conflicts():
    try:
        colleagues.configure({"hr": {"name": "Priya", "aliases": ["प्रिया"]}})
        assert colleagues.addressed("Priya, my leave balance?") == "hr"
        assert colleagues.addressed("प्रिया, मेरी छुट्टी?") == "hr"
        assert colleagues.addressed("Shruti, my leave balance?") is None  # old name gone
        assert colleagues.addressed("HR, my leave balance?") == "hr"  # titles stay
        with pytest.raises(ValueError, match="both"):
            colleagues.configure({"hr": {"name": "Ravi"}})
    finally:
        colleagues.configure({})


def _turn(agent, text):
    """Run agent's end-of-turn hook on text: the agent it hands to, or None."""
    session = mock.MagicMock()
    message = llm.ChatMessage(role="user", content=[text])
    with mock.patch.object(type(agent), "session", new=mock.PropertyMock(return_value=session)):
        try:
            asyncio.run(agent.on_user_turn_completed(llm.ChatContext(), message))
        except StopResponse:
            (new,), _ = session.update_agent.call_args
            assert new.call is agent.call  # same call: speaker, voices, room
            assert new.chat_ctx.items[-1].text_content == text  # it answers this turn
            return new
    session.update_agent.assert_not_called()
    return None


def _agents():
    from talkims.agents.hr import HRAgent
    from talkims.agents.inventory import InventoryAgent
    from talkims.agents.primary import Call, PrimaryAgent

    return PrimaryAgent, InventoryAgent, HRAgent, Call


def test_handoff_by_name_between_every_agent():
    primary, inventory, hr, call = _agents()
    cases = [
        (primary, "Shruti, how many leaves do I have?", hr),
        (primary, "Ravi, how much cement at Pune?", inventory),
        (hr, "Ravi, how much cement at Pune?", inventory),
        (inventory, "HR, I want to apply for leave.", hr),
        (hr, "Maya, what can you help me with?", primary),
        (inventory, "Maya, thanks.", primary),
    ]
    for start, text, expected in cases:
        new = _turn(start(call()), text)
        assert type(new) is expected, (start, text)
        assert (
            agent_voices.speaker(new.persona, "en-IN")
            == (agent_voices.DEFAULTS[expected.persona]["en-IN"])
        )  # it speaks in its own voice


def test_no_handoff_without_a_name_or_to_itself():
    primary, inventory, hr, call = _agents()
    assert _turn(primary(call()), "How many leaves do I have?") is None  # the LLM routes
    assert _turn(hr(call()), "Can I apply for three days?") is None  # the follow-up stays
    assert _turn(inventory(call()), "And what about Bangalore?") is None
    assert _turn(hr(call()), "Shruti, and sick leave?") is None  # already speaking to her
    assert _turn(hr(call()), "Ravi told me to apply for leave.") is None


def test_agents_know_their_names():
    primary, inventory, hr, call = _agents()
    from talkims.agents.primary import greeting

    assert "Maya" in greeting()
    assert "Your name is Shruti" in hr(call()).instructions
    assert "Your name is Ravi" in inventory(call()).instructions
    assert "Shruti is the HR specialist" in primary(call()).instructions
