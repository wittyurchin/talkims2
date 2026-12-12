"""Inventory: InvenTree's MCP tools on the seeded demo stock, and the agent end to end.

Needs InvenTree running and seeded (deploy/inventree; skipped otherwise). The agent test
talks to the real LLM (keys from the repo's .env; skipped without them), and the material
request it raises is a real purchase order, deleted afterwards.
"""

import asyncio
import json
import threading
from pathlib import Path
from unittest import mock

import pytest
from dotenv import dotenv_values
from test_identity import client, db_name  # noqa: F401  (shared fixtures)

from talkims.inventree import rest


@pytest.fixture
def inventree():
    """Part and location ids by name, from the running, seeded InvenTree."""
    try:
        parts, sites = asyncio.run(_catalogue())
    except Exception as e:  # not running, or not seeded
        pytest.skip(f"needs InvenTree (deploy/inventree): {e}")
    if "Cement OPC 53 grade" not in parts:
        pytest.skip("InvenTree is not seeded (uv run python -m talkims.inventree)")
    return parts, sites


async def _catalogue():
    parts, sites = await rest("GET", "/api/part/"), await rest("GET", "/api/stock/location/")
    return {p["name"]: p["pk"] for p in parts}, {s["name"]: s["pk"] for s in sites}


def test_mcp_tools_read_the_seeded_stock(inventree):
    from talkims.agents.inventory import MCP_TOOLS, inventree_tools

    parts, sites = inventree

    async def read():
        toolset = await inventree_tools().setup()
        try:
            tools = {t.info.name: t for t in toolset.tools}
            cement_at_pune = {"part": parts["Cement OPC 53 grade"], "location": sites["Pune Site"]}
            stock = await tools["list_stock_items"](raw_arguments=cement_at_pune)
            return tools, json.loads(stock)  # trimmed to the kept fields (brief)
        finally:
            await toolset.aclose()

    tools, stock = asyncio.run(read())
    assert sorted(tools) == sorted(MCP_TOOLS)  # 2 of the plugin's 56
    assert stock == [
        {"part": parts["Cement OPC 53 grade"], "location": sites["Pune Site"], "quantity": 420}
    ]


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
def test_agent_checks_stock_and_raises_a_request(api_url, client, inventree, monkeypatch):  # noqa: F811,E501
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

    assert stock[0][:2] == ["inventory", "list_stock_items"] and "420" in stock[1], stock
    assert "raise_material_request" not in ask[0] and "50" in ask[1], ask  # summary first
    assert confirm[0] == ["raise_material_request"] and "PO-" in confirm[1], confirm
    assert "list_purchase_orders" in status[0] and "ending" in status[1], status

    # The request is a real purchase order in InvenTree: 50 bags to Pune Site, for Ravi.
    newest = {"search": "Ravi Kumar", "ordering": "-reference"}
    [order] = asyncio.run(rest("GET", "/api/order/po/", params=newest))[:1]
    try:
        assert order["reference"] in confirm[1] and order["status_text"] == "Pending"
        assert order["destination"] == inventree[1]["Pune Site"]
        assert order["description"].startswith("50 bags of Cement OPC 53 grade for Pune Site")
        [line] = asyncio.run(rest("GET", "/api/order/po-line/", params={"order": order["pk"]}))
        assert line["quantity"] == 50
    finally:
        asyncio.run(rest("DELETE", f"/api/order/po/{order['pk']}/"))  # keep the demo clean
