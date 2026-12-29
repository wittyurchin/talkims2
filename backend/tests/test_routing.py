"""Named colleagues and the router: who answers each turn, and what the code does with it.

Unit tests need no keys. test_conversation_routes_by_meaning talks to the real router and
LLM (keys from the repo's .env; skipped without them) and a real api server.
"""

import asyncio
from unittest import mock

import pytest
from livekit.agents import StopResponse, llm
from pydantic import ValidationError
from test_hr import horilla  # noqa: F401
from test_identity import client, db_name  # noqa: F401  (shared fixtures)
from test_inventory import ENV, api_url, inventree, spoken  # noqa: F401

from talkims import agent_voices, colleagues, router
from talkims.agents import primary
from talkims.agents.hr import HRAgent
from talkims.agents.inventory import InventoryAgent


def decision(decision, capability, intent, confidence=0.9) -> router.Route:
    d = router.Decision(
        decision=decision, capability=capability, intent=intent, confidence=confidence
    )
    return router.Route(d, 0.5)


# --- the decision: validated, then acted on by plain code ------------------------------


def test_decision_must_be_one_of_the_colleagues_intents():
    assert decision("switch", "hr", "check_leave_balance").decision.capability == "hr"
    assert decision("continue", "inventory", "acknowledgement").decision  # any colleague
    for bad in [
        {"capability": "hr", "intent": "check_stock"},  # another colleague's workflow
        {"capability": "payroll", "intent": "unsupported"},  # not a capability
        {"capability": "hr", "intent": "run_payroll"},  # not an intent
        {"capability": "hr", "intent": "apply_for_leave", "confidence": 1.4},
    ]:
        fields = {"decision": "switch", "confidence": 0.9} | bad
        with pytest.raises(ValidationError):
            router.Decision(**fields)


def test_policy():
    stay = router.Route(None, 1.5, error="timeout after 1.5 s")
    cases = [
        (stay, "hr", ("hr", "")),  # failed or slow: whoever is talking answers
        (decision("continue", "hr", "apply_for_leave"), "hr", ("hr", "")),
        (decision("switch", "hr", "check_leave_balance"), "inventory", ("hr", "")),
        (decision("switch", "inventory", "check_stock"), "inventory", ("inventory", "")),
        (decision("switch", "hr", "apply_for_leave", 0.4), "inventory", ("general", "clarify")),
        (decision("clarify", "general", "ambiguous"), "inventory", ("general", "clarify")),
        (decision("unsupported", "general", "unsupported"), "hr", ("general", "unsupported")),
        (decision("switch", "general", "unsupported"), "hr", ("general", "unsupported")),
        (decision("switch", "unknown", "ambiguous"), "general", ("general", "clarify")),
    ]
    notes = {"": "", "clarify": router.CLARIFY, "unsupported": router.UNSUPPORTED}
    for route, active, (capability, note) in cases:
        assert router.policy(route, active) == router.Action(capability, notes[note]), route


def test_router_failures_are_returned_not_raised(monkeypatch):
    async def call(response=None, delay=0.0):
        async def generate_content(**_):
            await asyncio.sleep(delay)
            return response

        gemini = mock.MagicMock()
        gemini.aio.models.generate_content = generate_content
        monkeypatch.setattr(router, "_client", lambda key: gemini)
        return await router.route(
            "hi", "general", router.Task(), [], api_key="k", model="gemini-x", timeout=0.3
        )

    slow = asyncio.run(call(delay=1.0))
    assert slow.decision is None and "timeout" in slow.error
    garbled = asyncio.run(call(mock.MagicMock(text="not json")))
    assert garbled.decision is None and garbled.error.startswith("invalid")
    wrong = asyncio.run(call(mock.MagicMock(text='{"decision": "switch", "capability": "hr"}')))
    assert wrong.decision is None and wrong.error.startswith("invalid")


def test_router_on_a_model_sarvam_hosts(monkeypatch):
    raw = '{"decision": "switch", "capability": "hr", "intent": "check_leave_balance", '
    raw += '"confidence": 1, "reason": "leave"}'
    create = mock.AsyncMock()
    create.return_value.choices = [mock.MagicMock(message=mock.MagicMock(content=raw))]
    sarvam = mock.MagicMock()
    sarvam.chat.completions.create = create
    monkeypatch.setattr(router, "_sarvam", lambda key: sarvam)
    r = asyncio.run(
        router.route("chhutti?", "general", router.Task(), [], api_key="k", model="gemma4")
    )
    assert r.decision.capability == "hr" and r.error is None
    assert create.call_args.kwargs["response_format"]["json_schema"]["schema"] == router.SCHEMA


def test_router_sees_the_task_and_conversation_never_identity():
    task = router.Task("hr", "apply_for_leave", "awaiting_reply")
    prompt = router._prompt(
        "yes", "hr", task, [("user", "Leave on Friday"), ("hr", "Shall I submit it?")]
    )
    assert "Shruti (hr)" in prompt and "intent=apply_for_leave, state=awaiting_reply" in prompt
    assert "Shruti: Shall I submit it?" in prompt and prompt.endswith("message: yes")
    config = router._config("gemini-3.5-flash-lite")
    assert config.response_json_schema == router.SCHEMA and config.temperature == 0


# --- colleagues: names and voices, independent of routing -------------------------------


def test_colleagues_are_configurable(monkeypatch):
    assert [colleagues.name(c) for c in colleagues.CAPABILITIES] == [
        "Maya",
        "Ravi",
        "Shruti",
        "Vikram",
    ]
    renamed = colleagues.configure({"hr": {"name": "Priya"}})
    assert renamed["hr"]["name"] == "Priya" and renamed["hr"]["role"] == "the HR specialist"
    for bad in [{"payroll": {"name": "Anil"}}, {"hr": {"name": "Ravi"}}, {"hr": {"name": " "}}]:
        with pytest.raises(ValueError):
            colleagues.configure(bad)


def test_each_colleague_knows_who_they_are_and_has_their_own_voice():
    call = primary.Call()
    for agent, name, voice in [
        (primary.PrimaryAgent(call), "Maya", "aparna"),
        (InventoryAgent(call), "Ravi", "shubh"),
        (HRAgent(call), "Shruti", "suchitra"),
    ]:
        assert f"You are {name}," in agent.instructions
        assert "Maya" in agent.instructions and "Shruti" in agent.instructions  # the team
        assert [t.id for t in agent.tools if "back" in t.id or t.id in ("hr", "inventory")] == []
        for language in ("en-IN", "hi-IN", "od-IN"):  # Odia: the English voice
            assert agent_voices.speaker(agent.capability, language).startswith(voice)
    assert "Maya" in primary.greeting()


# --- the handoff itself -----------------------------------------------------------------


def _turn(agent, route: router.Route, text="How many leaves do I have?"):
    """End a turn on agent with this routing decision: (agent handed to, the turn's ctx)."""
    session = mock.MagicMock()
    message = llm.ChatMessage(role="user", content=[text])
    ctx = llm.ChatContext()

    async def decide(self, text):
        return route

    async def recognise(self, ctx):
        return None

    with (
        mock.patch.object(type(agent), "session", new=mock.PropertyMock(return_value=session)),
        mock.patch.object(primary.VoiceAgent, "_route", decide),
        mock.patch.object(primary.VoiceAgent, "_recognise", recognise),
        mock.patch.object(primary.VoiceAgent, "_record"),
    ):
        try:
            asyncio.run(agent.on_user_turn_completed(ctx, message))
        except StopResponse:
            (new,), _ = session.update_agent.call_args
            assert new.call is agent.call  # the same call: speaker, voices, task, room
            assert new.chat_ctx.items[-1].text_content == text  # it answers this turn
            return new, ctx
    session.update_agent.assert_not_called()
    return None, ctx


def test_switch_goes_straight_to_the_colleague():
    new, _ = _turn(InventoryAgent(), decision("switch", "hr", "check_leave_balance"))
    assert type(new) is HRAgent and new._note == ""
    assert new.call.task == router.Task("hr", "check_leave_balance", "in_progress")


def test_continue_or_no_decision_stays():
    hr = HRAgent()
    hr.call.task = router.Task("hr", "apply_for_leave", "awaiting_reply")
    assert _turn(hr, decision("continue", "hr", "apply_for_leave"), "Yes")[0] is None
    assert hr.call.task.intent == "apply_for_leave"  # the pending request is kept
    assert _turn(hr, router.Route(None, 1.5, error="timeout"), "Yes")[0] is None


def test_unclear_or_unsupported_goes_to_the_general_colleague():
    new, _ = _turn(HRAgent(), decision("unsupported", "general", "unsupported"))
    assert type(new) is primary.PrimaryAgent and new._note == router.UNSUPPORTED
    # Already with the general colleague: she stays, told to ask what they need.
    _, ctx = _turn(primary.PrimaryAgent(), decision("clarify", "general", "ambiguous"))
    assert ctx.items[-1].text_content == router.CLARIFY


# --- the real router and LLM, through LiveKit's end-of-turn path -------------------------


@pytest.mark.skipif(not ENV.get("GOOGLE_API_KEY"), reason="needs GOOGLE_API_KEY in .env")
def test_conversation_routes_by_meaning(api_url, client, inventree, horilla, monkeypatch):  # noqa: F811
    from livekit.agents import AgentSession

    from talkims.agents.providers import build_llm
    from talkims.platform.config import get_worker_settings

    for key in ("GOOGLE_API_KEY", "SARVAM_API_KEY", "TALKIMS_LLM_PROVIDER", "TALKIMS_LLM_MODEL"):
        if ENV.get(key):
            monkeypatch.setenv(key, ENV[key])
    monkeypatch.setenv("TALKIMS_API_URL", api_url)
    get_worker_settings.cache_clear()
    room = mock.MagicMock()
    room.name = "routing-room"
    room.local_participant.send_text = mock.AsyncMock()
    monkeypatch.setattr(primary, "get_job_context", lambda: mock.MagicMock(room=room))
    meera = client.ids["ACM-003"]
    call = primary.Call(
        speaker={"employee_id": meera, "code": "ACM-003", "name": "Meera Iyer"},
        note="Voice recognition: the person speaking sounds like Meera Iyer, Store incharge "
        "at Govindpura Plant, Rachit Packaging.",
    )

    async def conversation():
        async with AgentSession(llm=build_llm(get_worker_settings())) as session:
            await session.start(primary.PrimaryAgent(call))
            turns = []
            for text in [
                "Magenta ink kitni bachi hai?",  # to Ravi
                "Aur cyan?",  # a follow-up: Ravi again
                "Achha, meri chhutti kitni bachi hai?",  # a new topic: Shruti, directly
                "Ravi ne bola tha ki ink kam hai, woh baad mein dekhenge. Sick leave kitni hai?",
                "मेरी salary कब आएगी?",  # nobody handles payroll: Maya says so
            ]:
                turns.append((await spoken(session, text), session.current_agent.capability))
            return turns

    stock, follow, leave, mention, salary = asyncio.run(conversation())
    assert stock[0][0][:2] == ["->inventory", "list_stock_items"] and stock[1] == "inventory", stock
    assert not any(c.startswith("->") for c in follow[0][0]) and follow[1] == "inventory", follow
    assert leave[0][0][:2] == ["->hr", "get_my_leave_balance"] and leave[1] == "hr", leave
    assert mention[1] == "hr", mention  # a mention of Ravi is not a request for him
    assert salary[0][0][:1] == ["->general"] and salary[1] == "general", salary
