"""HR: leave in Horilla, read through horilla-mcp as each employee, and the agent end to end.

Needs Horilla running and seeded (deploy/horilla; skipped otherwise). The agent test talks
to the real LLM (keys from the repo's .env; skipped without them); the leave it applies for
is a real Horilla request, deleted afterwards.
"""

import asyncio
import json
from unittest import mock

import aiohttp
import pytest
from test_identity import client, db_name  # noqa: F401  (shared fixtures)
from test_inventory import ENV, api_url, inventree, spoken  # noqa: F401

from talkims.horilla import HorillaMCP, sign_in
from talkims.platform.config import get_horilla_settings

# Seeded (deploy/horilla/seed.py): Ravi (ACM-002) has 9 casual and 12 earned days left, 5 of
# them in a request waiting for approval; Sanjay (ACM-004) has 1 casual day left.


@pytest.fixture
def horilla():
    try:
        asyncio.run(sign_in("ACM-002"))
    except Exception as e:  # not running, or not seeded
        pytest.skip(f"needs Horilla (deploy/horilla): {e}")


def _balance(code: str) -> dict:
    async def read():
        server = HorillaMCP(lambda: code, allowed_tools=["get_my_leave_balance"])
        await server.initialize()
        try:
            rows = await server.call("get_my_leave_balance", {})
        finally:
            await server.aclose()
        return {r["leave_type_id"]["name"]: r["available_days"] for r in rows}

    return asyncio.run(read())


def test_mcp_answers_as_each_employee(horilla):
    async def both():  # two callers at the same time, one MCP server: each their own leave
        return await asyncio.gather(
            *(asyncio.to_thread(_balance, c) for c in ("ACM-002", "ACM-004"))
        )

    ravi, sanjay = asyncio.run(both())
    assert ravi == {"Casual Leave": 9, "Sick Leave": 8, "Earned Leave": 12}
    assert sanjay["Casual Leave"] == 1


async def _requests(code: str) -> list[dict]:
    token, _ = await sign_in(code)
    url = f"{get_horilla_settings().horilla_url}/api/leave/user-request/"
    async with aiohttp.ClientSession(headers={"Authorization": f"Bearer {token}"}) as http:
        async with http.get(url) as r:
            return (await r.json())["results"]


async def _delete_request(code: str, pk: int) -> None:
    token, _ = await sign_in(code)
    url = f"{get_horilla_settings().horilla_url}/api/leave/user-request/{pk}/"
    async with aiohttp.ClientSession(headers={"Authorization": f"Bearer {token}"}) as http:
        async with http.delete(url) as r:
            assert r.status < 300, await r.text()


@pytest.mark.skipif(not ENV.get("GOOGLE_API_KEY"), reason="needs GOOGLE_API_KEY in .env")
def test_agent_handles_leave_then_inventory(api_url, client, horilla, inventree, monkeypatch):  # noqa: F811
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
    speaker = {
        "employee_id": ravi, "code": "ACM-002", "name": "Ravi Kumar", "site": "Govindpura Plant",
    }  # fmt: skip
    call = primary.Call(
        speaker=speaker,
        note="Voice recognition: the person speaking sounds like Ravi Kumar, Site "
        "supervisor at Govindpura Plant, Rachit Packaging.",
    )
    before = {r["id"] for r in asyncio.run(_requests("ACM-002"))}

    async def conversation():
        async with AgentSession(llm=build_llm(get_worker_settings())) as session:
            await session.start(primary.PrimaryAgent(call))
            turns = []
            for text in [
                "How many casual leaves do I have left?",
                "I need casual leave next Monday and Tuesday, for a family function.",
                "Yes, please apply.",
                "My PIN is 111111.",  # wrong
                "Sorry, it's 602948.",
                "What's the status of my last leave request?",
                "Thanks. Also, how much magenta ink do we have?",
            ]:
                turns.append(await spoken(session, text))
            return turns

    try:
        balance, ask, yes, wrong, right, status, ink = asyncio.run(conversation())
    finally:
        new = [r for r in asyncio.run(_requests("ACM-002")) if r["id"] not in before]
        for r in new:
            asyncio.run(_delete_request("ACM-002", r["id"]))  # keep the demo data as seeded

    # Straight to HR; it may look at pending requests too (its instructions allow it).
    assert balance[0][0] == "->hr" and "get_my_leave_balance" in balance[0], balance
    assert "9" in balance[1], balance
    assert "apply_for_leave" not in ask[0] + yes[0], (ask, yes)  # summary, then the PIN
    assert "PIN" in yes[1] or "pin" in yes[1], yes
    assert "confirm_pin" in wrong[0] and "apply_for_leave" not in wrong[0], wrong
    assert right[0][-2:] == ["confirm_pin", "apply_for_leave"], right
    assert "list_my_leave_requests" in status[0], status
    # Straight to inventory: no colleague hands back to the general one first.
    assert ink[0][:2] == ["->inventory", "list_stock_items"] and "6" in ink[1], ink

    [made] = new  # one real request in Horilla: casual leave, Monday and Tuesday (2 days)
    assert made["leave_type_id"]["name"] == "Casual Leave" and made["status"] == "requested"
    assert made["requested_days"] == 2 and str(made["id"]) in right[1], (made, right)
    assert json.dumps(made)  # the request as Horilla stored it
