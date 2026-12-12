"""Inventory: InvenTree's MCP tools on the demo company's stock, and the agent end to end.

Needs InvenTree running with Rachit Packaging loaded (deploy/inventree and
talkims.inventree_seed; skipped otherwise). The agent test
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
    if "Magenta Ink" not in parts:
        pytest.skip("InvenTree is not seeded (uv run python -m talkims.inventree_seed)")
    return parts, sites


async def _catalogue():
    parts, stores = await rest("GET", "/api/part/"), await rest("GET", "/api/stock/location/")
    return {p["name"]: p["pk"] for p in parts}, {s["name"]: s["pk"] for s in stores}


def test_mcp_tools_read_the_seeded_stock(inventree):
    from talkims.agents.inventory import MCP_TOOLS, inventree_tools

    parts, stores = inventree
    magenta = {"part": parts["Magenta Ink"], "location": stores["Ink & Chemical Store"]}

    async def read():
        toolset = await inventree_tools().setup()
        try:
            tools = {t.info.name: t for t in toolset.tools}
            stock = await tools["list_stock_items"](raw_arguments=magenta)
            low = await tools["list_parts"](raw_arguments={"filters": {"low_stock": True}})
            return tools, json.loads(stock), json.loads(low)  # trimmed to the kept fields
        finally:
            await toolset.aclose()

    tools, stock, low = asyncio.run(read())
    assert sorted(tools) == sorted(MCP_TOOLS)  # 4 of the plugin's 56
    assert stock == [{**magenta, "quantity": 6}]  # kg; its minimum is 10
    assert "Magenta Ink" in {p["name"] for p in low}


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

    # Ravi's voice was recognised.
    ravi = client.ids["ACM-002"]
    speaker = {"employee_id": ravi, "name": "Ravi Kumar", "site": "Govindpura Plant"}
    call = primary.Call(
        speaker=speaker,
        note="Voice recognition: the person speaking sounds like Ravi Kumar, Production "
        "supervisor, Rachit Packaging. Their site is Govindpura Plant.",
    )

    async def conversation():
        async with AgentSession(llm=build_llm(get_worker_settings())) as session:
            await session.start(primary.PrimaryAgent(call))
            turns = []
            for text in [
                "How much magenta ink do we have?",
                "Order 25 kg more of it.",
                "Yes, please go ahead.",
                "What is the status of that request?",
            ]:
                turns.append(_said(await session.run(user_input=text)))
            return turns

    stock, ask, confirm, status = asyncio.run(conversation())

    assert stock[0][:2] == ["inventory", "list_stock_items"] and "6" in stock[1], stock
    assert "raise_material_request" not in ask[0] and "25" in ask[1], ask  # summary first
    assert confirm[0] == ["raise_material_request"] and "PO-" in confirm[1], confirm
    assert "Paras" in confirm[1], confirm  # the supplier
    assert "list_purchase_orders" in status[0] and "ending" in status[1], status

    # The request is a real purchase order to the ink's supplier, for its store, at its price.
    newest = {"search": "Ravi Kumar", "ordering": "-reference"}
    [order] = asyncio.run(rest("GET", "/api/order/po/", params=newest))[:1]
    try:
        assert order["reference"] in confirm[1] and order["status_text"] == "Pending"
        assert order["destination"] == inventree[1]["Ink & Chemical Store"]
        assert order["supplier_name"] == "Paras Products"
        assert order["description"].startswith("25 kg of Magenta Ink for Ink & Chemical Store")
        [line] = asyncio.run(rest("GET", "/api/order/po-line/", params={"order": order["pk"]}))
        assert (line["quantity"], line["purchase_price"]) == (25, 580)
    finally:
        asyncio.run(rest("DELETE", f"/api/order/po/{order['pk']}/"))  # keep the demo clean
