"""Memory: a recognised employee's earlier calls, never anyone else's.

The agent test talks to the real LLM (keys from the repo's .env; skipped without them),
with InvenTree and Horilla running (skipped otherwise), over three calls: Ravi raises a
material request, comes back in a new call, then Meera and an unknown voice speak.
"""

import asyncio
from unittest import mock

import pytest
from test_hr import horilla  # noqa: F401
from test_identity import client, db_name  # noqa: F401  (shared fixtures)
from test_inventory import ENV, api_url, inventree, spoken  # noqa: F401

from talkims.inventree import rest


def line(room, role, text, at, employee_id):
    return {"room": room, "role": role, "text": text, "employee_id": employee_id, "spoken_at": at}


def test_memory_is_only_the_employees_own(client):  # noqa: F811
    ravi, meera = client.ids["ACM-002"], client.ids["ACM-003"]
    for body in [
        line("call-1", "user", "We are short of magenta ink.", "2026-12-10T10:00:00Z", ravi),
        line("call-1", "assistant", "Magenta Ink: 6 kg left.", "2026-12-10T10:00:05Z", ravi),
        line("call-1", "user", "Meera here, any ink for me?", "2026-12-10T10:01:00Z", meera),
        line("call-2", "user", "Order 25 kg of it.", "2026-12-11T09:00:00Z", ravi),
        line("call-2", "user", "My PIN is 6 0 2 9 4 8.", "2026-12-11T09:00:10Z", ravi),
        line("call-2", "assistant", "Done: PO-0042, Pending.", "2026-12-11T09:00:15Z", ravi),
    ]:
        assert client.post("/api/conversations", json=body).status_code == 204

    last = client.get("/api/conversations/memory", params={"employee_id": ravi}).json()
    assert last["day"] == "Friday 11 December"
    said = [x["text"] for x in last["lines"]]
    assert said[1] == "My PIN is (number withheld)." and "PO-0042" in said[2]  # never a PIN

    # the current call is not "an earlier call"
    now = client.get("/api/conversations/memory", params={"employee_id": ravi, "room": "call-2"})
    assert now.json()["day"] == "Thursday 10 December"

    [found] = client.get(
        "/api/conversations/search", params={"employee_id": ravi, "topic": "ink shortage"}
    ).json()
    assert [x["text"] for x in found["lines"]] == [
        "We are short of magenta ink.",
        "Magenta Ink: 6 kg left.",
    ]  # not Meera's line from the same call
    [last] = client.get("/api/conversations/search", params={"employee_id": ravi}).json()
    assert "PO-0042" in last["lines"][-1]["text"]

    theirs = client.get("/api/conversations/memory", params={"employee_id": meera}).json()
    assert theirs["lines"] == [{"role": "user", "text": "Meera here, any ink for me?"}]
    assert client.get("/api/conversations/memory").status_code == 422  # never by name


def _recogniser(monkeypatch, who: list):
    """Voice recognition that hears whoever who[0] is (a speaker dict or None)."""
    from talkims.agents import primary

    monkeypatch.setattr(primary.Call, "turn_speech", lambda self: b"\0" * 2 * primary.RATE * 2)

    async def identify(self, pcm, current):
        return {"match": who[0], "ranking": [], "seconds": 2.0}

    monkeypatch.setattr(primary.VoiceAgent, "_identify", identify)


def person(client, code, name, role):  # noqa: F811
    where = {"site": "Govindpura Plant", "organisation": "Rachit Packaging", "score": 0.8}
    return {"employee_id": client.ids[code], "code": code, "name": name, "role": role} | where


def test_speaker_change_replaces_memory(client, monkeypatch):  # noqa: F811
    from livekit.agents import llm

    from talkims.agents import primary

    ravi = person(client, "ACM-002", "Ravi Kumar", "Site supervisor")
    meera = person(client, "ACM-003", "Meera Iyer", "Site engineer")
    memories = {
        ravi["employee_id"]: {"day": "Friday", "lines": [{"role": "assistant", "text": "PO-0042"}]},
        meera["employee_id"]: None,  # never called before
    }

    async def get(self, path, params):
        return memories[params["employee_id"]]

    monkeypatch.setattr(primary.VoiceAgent, "_get", get)
    room = mock.MagicMock()
    room.local_participant.set_attributes = mock.AsyncMock()
    monkeypatch.setattr(primary, "get_job_context", lambda: mock.MagicMock(room=room))
    who = [ravi]
    _recogniser(monkeypatch, who)
    agent = primary.PrimaryAgent()

    def turn():
        ctx = llm.ChatContext()
        asyncio.run(agent._recognise(ctx))
        return ctx.items[-1].text_content if ctx.items else ""

    said = turn()
    assert "PO-0042" in agent.call.note and "PO-0042" in agent.instructions
    assert "welcoming them back" in said

    who[0] = meera
    said = turn()
    assert "PO-0042" not in agent.instructions and "Memory of" not in agent.instructions
    assert "different person from Ravi Kumar" in said
    assert primary.OTHER_PERSON in agent.instructions and "Ravi Kumar" not in agent.instructions

    who[0] = None
    turn()
    assert "Don't use a name" in agent.instructions and "Memory of" not in agent.instructions
    assert primary.OTHER_PERSON in agent.instructions and "Meera Iyer" not in agent.instructions


@pytest.mark.skipif(not ENV.get("GOOGLE_API_KEY"), reason="needs GOOGLE_API_KEY in .env")
def test_agent_remembers_across_calls(api_url, client, inventree, horilla, monkeypatch):  # noqa: F811
    from livekit.agents import AgentSession

    from talkims.agents import primary
    from talkims.agents.providers import build_llm
    from talkims.platform.config import get_worker_settings

    for key in ("GOOGLE_API_KEY", "SARVAM_API_KEY", "TALKIMS_LLM_PROVIDER", "TALKIMS_LLM_MODEL"):
        if ENV.get(key):
            monkeypatch.setenv(key, ENV[key])
    monkeypatch.setenv("TALKIMS_API_URL", api_url)
    get_worker_settings.cache_clear()
    room = mock.MagicMock()
    room.local_participant.send_text = mock.AsyncMock()  # the latency shown
    room.local_participant.set_attributes = mock.AsyncMock()  # the speaker shown
    monkeypatch.setattr(primary, "get_job_context", lambda: mock.MagicMock(room=room))
    ravi = person(client, "ACM-002", "Ravi Kumar", "Production supervisor")
    meera = person(client, "ACM-003", "Meera Iyer", "Site engineer")
    who: list = [None]
    _recogniser(monkeypatch, who)

    def call(name, turns):
        """One call in its own room: (speaker, text) per turn, each turn spoken (voice
        recognition, memory and routing run, as they do on a phone)."""
        room.name = name

        async def run():
            async with AgentSession(llm=build_llm(get_worker_settings())) as session:
                first = primary.PrimaryAgent()
                await session.start(first)
                said = []
                for speaker, text in turns:
                    who[0] = speaker
                    said.append(await spoken(session, text))
                await asyncio.gather(*first.call.saving)  # the transcript reaches the api
                return said

        return asyncio.run(run())

    mine = {"search": "Ravi Kumar"}
    before = {o["pk"] for o in asyncio.run(rest("GET", "/api/order/po/", params=mine))}
    try:
        # Call 1: Ravi reports a shortage and raises a request (with his PIN).
        call("call-1", [
            (ravi, "We are running short of magenta ink. How much is left?"),
            (ravi, "Order 25 kg more of it."),
            (ravi, "Yes, go ahead."),
            (ravi, "My PIN is 602948."),
        ])  # fmt: skip
        [order] = [o for o in asyncio.run(rest("GET", "/api/order/po/", params=mine))
                   if o["pk"] not in before]  # fmt: skip
        remembered = client.get("/api/conversations/memory", params={"employee_id": ravi[
            "employee_id"]}).json()  # fmt: skip
        assert order["reference"] in str(remembered) and "602948" not in str(remembered)
        # The supplier accepted it after the call: InvenTree now says Placed, not Pending.
        asyncio.run(rest("POST", f"/api/order/po/{order['pk']}/issue/", json={}))

        # Call 2: Ravi comes back; then Meera speaks on the same phone.
        update, shortage, leave, meera_asks = call("call-2", [
            (ravi, "Any update on that ink request?"),
            (ravi, "What did we discuss about the ink shortage?"),
            (ravi, "Okay. And did my leave request get approved?"),
            (meera, "Hi, what's the status of my material requests?"),
        ])  # fmt: skip
        # Call 3: a voice no one knows.
        [unknown] = call("call-3", [(None, "What did we discuss last time about the ink?")])
    finally:  # keep the demo data as seeded
        for o in asyncio.run(rest("GET", "/api/order/po/", params=mine)):
            if o["pk"] not in before:
                asyncio.run(rest("POST", f"/api/order/po/{o['pk']}/cancel/", json={}))
                asyncio.run(rest("DELETE", f"/api/order/po/{o['pk']}/"))

    ref = order["reference"]
    assert "list_purchase_orders" in update[0] and "laced" in update[1], update  # live status
    assert "earlier_calls" in shortage[0] and "agenta" in shortage[1], shortage
    assert "->hr" in leave[0] and "list_my_leave_requests" in leave[0], leave
    assert "approv" in leave[1].lower(), leave  # still waiting for approval, from Horilla
    # Nothing of Ravi's (the reference alone may match the instructions' "like PO-0007")
    assert "agenta" not in meera_asks[1] and "25" not in meera_asks[1], meera_asks
    assert "Ravi Kumar" not in meera_asks[1], meera_asks
    assert "Meera" in meera_asks[1], meera_asks
    assert ref not in unknown[1] and "6 kg" not in unknown[1], unknown
