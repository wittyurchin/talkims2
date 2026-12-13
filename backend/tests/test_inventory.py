"""Inventory: InvenTree's MCP tools on the demo company's stock, and the agent end to end.

Needs InvenTree running with Rachit Packaging loaded (deploy/inventree and
talkims.inventree_seed; skipped otherwise). The agent test
talks to the real LLM (keys from the repo's .env; skipped without them), and the material
request it raises is a real purchase order, deleted afterwards.
"""

import asyncio
import json
import threading
import time
from datetime import date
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
    assert sorted(tools) == sorted(MCP_TOOLS)  # 6 of the plugin's 56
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


async def spoken(session, text: str) -> tuple[list[str], str]:
    """One spoken turn, ended the way speech-to-text ends it (LiveKit's own end-of-turn
    path), so on_user_turn_completed runs: voice recognition and routing. Text-mode
    session.run() skips that hook. Returns the tools called, with "->capability" for a
    handoff, and what the colleagues said."""
    from livekit.agents.voice.audio_recognition import _EndOfTurnInfo, _EndOfTurnMetrics

    calls: list[str] = []
    said: list[str] = []

    def on_item(ev):
        if ev.item.type == "message" and ev.item.role == "assistant":
            said.append(ev.item.text_content or "")

    def on_tools(ev):
        calls.extend(f.name for f in ev.function_calls)

    session.on("conversation_item_added", on_item)
    session.on("function_tools_executed", on_tools)
    before, now = session.current_agent, time.time()
    session._activity.on_end_of_turn(
        _EndOfTurnInfo(False, text, 1.0, _EndOfTurnMetrics(now - 1, now, 0.0, 0.0))
    )
    quiet, deadline = 0, time.time() + 60
    while quiet < 5 and time.time() < deadline:  # idle for 0.5 s: the reply is done
        await asyncio.sleep(0.1)
        turn = session._activity._user_turn_completed_atask
        busy = session.current_speech is not None or (turn is not None and not turn.done())
        # Every turn gets a reply: a colleague may first read its system (InvenTree's
        # catalogue) or run a slow tool, with nothing scheduled to say in between.
        busy |= not said
        quiet = 0 if busy else quiet + 1
    session.off("conversation_item_added", on_item)
    session.off("function_tools_executed", on_tools)
    if session.current_agent is not before:
        calls.insert(0, f"->{session.current_agent.capability}")
    return calls, " ".join(said)


def ravi_says(texts, api_url, client, monkeypatch):  # noqa: F811
    """A call in which Ravi Kumar, recognised by his voice, says each text: one spoken()
    result per turn. The real LLM, starting with the general colleague."""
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

    ravi = client.ids["ACM-002"]
    speaker = {"employee_id": ravi, "code": "ACM-002", "name": "Ravi Kumar"}
    call = primary.Call(
        speaker=speaker,
        note="Voice recognition: the person speaking sounds like Ravi Kumar, Production "
        "supervisor, Rachit Packaging. Their site is Govindpura Plant.",
    )

    async def conversation():
        async with AgentSession(llm=build_llm(get_worker_settings())) as session:
            await session.start(primary.PrimaryAgent(call))
            return [await spoken(session, text) for text in texts]

    return asyncio.run(conversation())


@pytest.mark.skipif(not ENV.get("GOOGLE_API_KEY"), reason="needs GOOGLE_API_KEY in .env")
def test_agent_checks_stock_and_raises_a_request(api_url, client, inventree, monkeypatch):  # noqa: F811,E501
    def conversation():
        return ravi_says(
            [
                "How much magenta ink do we have?",
                "Order 25 kg more of it.",
                "Yes, please go ahead.",
                "My PIN is 602948.",
                "What is the status of that request?",
            ],
            api_url,
            client,
            monkeypatch,
        )

    mine = {"search": "Ravi Kumar"}
    before = {o["pk"] for o in asyncio.run(rest("GET", "/api/order/po/", params=mine))}
    try:
        stock, ask, yes, confirm, status = conversation()
        new = [o for o in asyncio.run(rest("GET", "/api/order/po/", params=mine))
               if o["pk"] not in before]  # fmt: skip
        lines = [asyncio.run(rest("GET", "/api/order/po-line/", params={"order": o["pk"]}))
                 for o in new]  # fmt: skip
    finally:  # keep the demo data as seeded, even when an assertion below fails
        for o in asyncio.run(rest("GET", "/api/order/po/", params=mine)):
            if o["pk"] not in before:
                asyncio.run(rest("DELETE", f"/api/order/po/{o['pk']}/"))

    assert stock[0][:2] == ["->inventory", "list_stock_items"] and "6" in stock[1], stock
    assert "raise_material_request" not in ask[0] and "25" in ask[1], ask  # summary first
    assert "raise_material_request" not in yes[0] and "PIN" in yes[1].upper(), yes  # PIN first
    assert confirm[0] == ["confirm_pin", "raise_material_request"], confirm
    assert "PO-" in confirm[1], confirm
    assert "Paras" in confirm[1], confirm  # the supplier
    assert "list_purchase_orders" in status[0] and "ending" in status[1], status

    # One real purchase order to the ink's supplier, for its store, at its price, by the
    # employee who gave the PIN.
    [order] = new
    assert order["reference"] in confirm[1] and order["status_text"] == "Pending"
    assert order["destination"] == inventree[1]["Ink & Chemical Store"]
    assert order["supplier_name"] == "Paras Products"
    assert order["description"].startswith("25 kg of Magenta Ink for Ink & Chemical Store")
    assert "by Ravi Kumar" in order["description"]
    [[line]] = lines
    assert (line["quantity"], line["purchase_price"]) == (25, 580)


@pytest.mark.skipif(not ENV.get("GOOGLE_API_KEY"), reason="needs GOOGLE_API_KEY in .env")
def test_agent_plans_the_day_and_reports_production(api_url, client, inventree, monkeypatch):  # noqa: F811,E501
    """The floor worker's day, on a build order of its own (400 pizza boxes): what is to be
    made, the material it needs, then 100 made and 5 wasted. Undone afterwards."""
    parts, stores = inventree
    get = lambda path, **params: asyncio.run(rest("GET", path, params=params))  # noqa: E731
    post = lambda path, **body: asyncio.run(rest("POST", path, json=body))  # noqa: E731

    def undo():  # stock back, the test's order and its boxes gone (also one a killed run left)
        for build in get("/api/build/", search=title):
            for used in get("/api/stock/", consumed_by=build["pk"]):
                [source] = get("/api/stock/", part=used["part"], in_stock="true")
                post("/api/stock/add/", items=[{"pk": source["pk"], "quantity": used["quantity"]}])
                asyncio.run(rest("DELETE", f"/api/stock/{used['pk']}/"))
            for box in get("/api/stock/", build=build["pk"]):
                asyncio.run(rest("DELETE", f"/api/stock/{box['pk']}/"))
            post(f"/api/build/{build['pk']}/cancel/")
            asyncio.run(rest("DELETE", f"/api/build/{build['pk']}/"))

    title = "Pizza boxes (test)"
    undo()
    order = post("/api/build/", part=parts["Pizza Box"], quantity=400, title=title,
                 destination=stores["Finished Goods Store"],
                 target_date=str(date.today()))  # fmt: skip  (due first: it gets named)
    path = f"/api/build/{order['pk']}"
    try:
        plan, material, report, yes, pin = ravi_says(
            [
                "What do we have to make today?",
                "How much material does the pizza box order need?",
                "On that pizza box order I made 100 boxes and 5 got wasted. "
                "Material used was as per standard.",
                "Yes, that is right.",
                "My PIN is 602948.",
            ],
            api_url,
            client,
            monkeypatch,
        )
        after = get(f"{path}/")
        lines = get("/api/build/line/", build=order["pk"], consumable="false")
        made = {s["status_text"]: s["quantity"] for s in get("/api/stock/", build=order["pk"])}
    finally:  # keep the demo data as seeded
        undo()

    assert plan[0][:2] == ["->inventory", "list_build_orders"] and "izza" in plan[1], plan
    assert "list_build_lines" in material[0] and "uplex" in material[1], material
    assert "report_production" not in report[0] + yes[0], (report, yes)  # summary, then PIN
    assert pin[0] == ["confirm_pin", "report_production"] and "100" in pin[1], pin
    assert (after["status_text"], after["completed"]) == ("Production", 100)
    assert made == {"OK": 100, "Rejected": 5}
    # Both reels on its bill: 105 of 400 boxes' worth left the Paper Godown.
    assert [ln["consumed"] for ln in lines] == [
        round(ln["quantity"] * 105 / 400, 2) for ln in lines
    ]


def test_a_write_needs_the_pin_of_the_person_speaking():
    """Checked in code, whatever the LLM does: no PIN, or the PIN of someone else."""
    from livekit.agents import ToolError

    from talkims.agents import primary
    from talkims.agents.inventory import InventoryAgent

    ravi = {"employee_id": "r", "code": "ACM-002", "name": "Ravi Kumar"}
    meera = {"employee_id": "m", "code": "ACM-003", "name": "Meera Iyer"}
    agent = InventoryAgent(primary.Call(speaker=ravi))
    with pytest.raises(ToolError):
        agent._pinned()  # recognised by voice only
    agent.call.pin_ok = ravi
    assert agent._pinned()["name"] == "Ravi Kumar"
    agent.call.speaker = meera  # now someone else is speaking
    with pytest.raises(ToolError):
        agent._pinned()
