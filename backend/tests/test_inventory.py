"""Inventory: stock lookups and material requests, in the api and through the agents.

The agent test talks to the real LLM (keys from the repo's .env; skipped without them)
and the agents' tools call a real api server on a throwaway database.
"""

import asyncio
import threading
from pathlib import Path
from unittest import mock

import pytest
from dotenv import dotenv_values
from sqlalchemy import select
from test_identity import client, db_name  # noqa: F401  (shared fixtures)

from talkims.platform import database


def test_stock_by_item_and_site(client):  # noqa: F811
    catalogue = client.get("/api/inventory").json()
    assert len(catalogue["items"]) == 7 and "Nashik Site" in catalogue["sites"]

    [cement] = client.get("/api/inventory/stock", params={"item": "cement", "site": "pune"}).json()
    assert (cement["site"], cement["quantity"], cement["unit"]) == ("Pune Site", 420, "bags")

    steel = client.get("/api/inventory/stock", params={"item": "steel", "site": "Pune Site"}).json()
    assert [(s["item"], s["running_low"]) for s in steel] == [
        ("TMT steel bar 12 mm", False),
        ("TMT steel bar 16 mm", True),
    ]
    cables = client.get("/api/inventory/stock", params={"item": "electrical cables"}).json()
    assert {(c["site"], c["running_low"]) for c in cables} == {
        ("Chakan Warehouse", False),
        ("Pune Site", True),
    }
    [none] = client.get("/api/inventory/stock", params={"item": "cement", "site": "Mumbai"}).json()
    assert none["quantity"] == 0

    missing = client.get("/api/inventory/stock", params={"item": "gravel"})
    assert missing.status_code == 404 and "Cement OPC 53 grade" in missing.json()["detail"]
    nowhere = client.get("/api/inventory/stock", params={"item": "cement", "site": "Delhi"})
    assert nowhere.status_code == 404 and "Pune Site" in nowhere.json()["detail"]


def test_material_request_is_saved_and_found(client):  # noqa: F811
    ravi = client.ids["ACM-002"]
    ambiguous = {"item": "steel", "quantity": 2, "site": "Pune Site"}
    assert client.post("/api/inventory/requests", json=ambiguous).status_code == 409

    body = {"item": "cement", "quantity": 50, "site": "Pune Site", "employee_id": ravi}
    created = client.post("/api/inventory/requests", json=body).json()
    assert created["reference"].startswith("MR-") and created["status"] == "Submitted"
    assert (created["quantity"], created["requested_by"]) == (50, "Ravi Kumar")

    number = created["reference"].removeprefix("MR-")
    [by_ref] = client.get("/api/inventory/requests", params={"reference": f"mr {number}"}).json()
    [by_person] = client.get("/api/inventory/requests", params={"employee_id": ravi}).json()
    for found in (by_ref, by_person):
        assert (found["reference"], found["status"]) == (created["reference"], "Submitted")
    assert client.get("/api/inventory/requests").status_code == 422


# --- the agents, with the real LLM and a real api server --------------------------------

ENV = dotenv_values(Path(__file__).resolve().parents[2] / ".env")


@pytest.fixture
def api_url(client):  # noqa: F811  (seeded throwaway database)
    import uvicorn

    from talkims import main

    server = uvicorn.Server(uvicorn.Config(main.create_app(), port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        threading.Event().wait(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(5)


def _said(result) -> tuple[list[str], str]:
    """The tools called and the agent's reply in one turn."""
    calls = [e.item.name for e in result.events if e.type == "function_call"]
    reply = " ".join(e.item.text_content or "" for e in result.events if e.type == "message")
    return calls, reply


@pytest.mark.skipif(not ENV.get("GOOGLE_API_KEY"), reason="needs GOOGLE_API_KEY in .env")
def test_agent_checks_stock_and_raises_a_request(api_url, client, monkeypatch):  # noqa: F811
    from livekit.agents import AgentSession

    from talkims.agents import primary
    from talkims.agents.providers import build_llm
    from talkims.models.inventory import MaterialRequest
    from talkims.platform.config import get_worker_settings

    for key in ("GOOGLE_API_KEY", "SARVAM_API_KEY", "TALKIMS_LLM_PROVIDER", "TALKIMS_LLM_MODEL"):
        if ENV.get(key):
            monkeypatch.setenv(key, ENV[key])
    monkeypatch.setenv("TALKIMS_API_URL", api_url)
    get_worker_settings.cache_clear()
    room = mock.MagicMock()
    room.name = "test-room"
    room.local_participant.send_text = mock.AsyncMock()  # the latency shown
    monkeypatch.setattr(primary, "get_job_context", lambda: mock.MagicMock(room=room))

    # Ravi's voice was recognised: his site (Pune) is the default.
    ravi = client.ids["ACM-002"]
    speaker = {"employee_id": ravi, "name": "Ravi Kumar", "site": "Pune Site"}
    call = primary.Call(
        speaker=speaker,
        note="Voice recognition: the person speaking sounds like Ravi Kumar, Site "
        "supervisor, Acme Infra Pvt Ltd. Their site is Pune Site.",
    )

    async def conversation():
        async with AgentSession(llm=build_llm(get_worker_settings())) as session:
            await session.start(primary.PrimaryAgent(call))
            turns = []
            for text in [
                "How much cement do we have?",
                "I need 50 bags of cement for my site.",
                "Yes, please go ahead.",
                "What is the status of that request?",
            ]:
                turns.append(_said(await session.run(user_input=text)))
            return turns

    stock, ask, confirm, status = asyncio.run(conversation())

    assert stock[0][:2] == ["inventory", "check_stock"] and "420" in stock[1], stock
    assert "raise_material_request" not in ask[0] and "50" in ask[1], ask  # summary first
    assert confirm[0] == ["raise_material_request"] and "MR-" in confirm[1], confirm
    assert "request_status" in status[0] and "ubmitted" in status[1], status

    with database._sessionmaker()() as db:
        [saved] = db.scalars(select(MaterialRequest))
        assert (saved.quantity, saved.site.name, saved.status) == (50, "Pune Site", "Submitted")
        assert str(saved.employee_id) == ravi and saved.room == "test-room"
        assert f"MR-{saved.number}" in confirm[1]
