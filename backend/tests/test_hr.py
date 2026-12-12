"""HR: leave balances and leave requests, in the api and through the agents.

The agent test talks to the real LLM (keys from the repo's .env; skipped without them)
and the agents' tools call a real api server on a throwaway database.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from test_identity import client, db_name  # noqa: F401  (shared fixtures)
from test_inventory import ENV, _said, api_url, inventree  # noqa: F401

from talkims.platform import database

# Seeded (hr.PROFILES, in employee code order): Ravi (ACM-002) has 9 casual and 12 earned
# days left, 5 of them in a pending request; Sanjay (ACM-004) has 1 casual day left.


def test_leave_balance(client):  # noqa: F811
    ravi = client.ids["ACM-002"]
    found = client.get("/api/hr/leave/balances", params={"employee_id": ravi}).json()
    assert found["employee"] == "Ravi Kumar"
    left = {
        b["leave_type"]: (b["days_left"], b["days_in_pending_requests"]) for b in found["balances"]
    }  # noqa: E501
    assert left == {"Casual leave": (9, 0), "Sick leave": (8, 0), "Earned leave": (12, 5)}

    by_name = client.get("/api/hr/leave/balances", params={"employee": "ravi"}).json()
    assert by_name == found
    misheard = client.get("/api/hr/leave/balances", params={"employee": "Sanjai"}).json()
    assert misheard["employee"] == "Sanjay Patel"  # speech-to-text spelling
    assert client.get("/api/hr/leave/balances", params={"employee": "nobody"}).status_code == 404
    assert client.get("/api/hr/leave/balances").status_code == 422


def test_leave_request_is_saved_and_found(client):  # noqa: F811
    ravi, sanjay = client.ids["ACM-002"], client.ids["ACM-004"]
    body = {
        "employee_id": ravi,
        "leave_type": "CL",
        "start_date": "2026-12-18",  # Friday to Monday: 2 working days
        "end_date": "2026-12-21",
        "reason": "Family function",
    }
    created = client.post("/api/hr/leave/requests", json=body).json()
    assert created["reference"].startswith("LR-") and created["status"] == "Submitted"
    assert (created["leave_type"], created["working_days"]) == ("Casual leave", 2)

    number = created["reference"].removeprefix("LR-")
    [by_ref] = client.get("/api/hr/leave/requests", params={"reference": f"lr {number}"}).json()
    latest = client.get("/api/hr/leave/requests", params={"employee_id": ravi}).json()
    assert by_ref == latest[0] == created
    assert [r["status"] for r in latest[1:]] == ["Submitted", "Rejected", "Approved"]

    too_many = body | {"employee_id": sanjay, "start_date": "2026-12-14", "end_date": "2026-12-16"}
    refused = client.post("/api/hr/leave/requests", json=too_many)
    assert refused.status_code == 409 and "has only 1 left" in refused.json()["detail"]
    weekend = body | {"start_date": "2026-12-19", "end_date": "2026-12-20"}
    assert client.post("/api/hr/leave/requests", json=weekend).status_code == 422
    backwards = body | {"start_date": "2026-12-21", "end_date": "2026-12-18"}
    assert client.post("/api/hr/leave/requests", json=backwards).status_code == 422
    assert client.post("/api/hr/leave/requests", json=body | {"leave_type": "x"}).status_code == 404


def test_applied_on_is_the_date_in_india(client, monkeypatch):  # noqa: F811
    from talkims.models.hr import LeaveRequest

    late_evening_utc = datetime(2026, 12, 11, 19, 0, tzinfo=UTC)  # 00:30 on the 12th in India
    created_at = LeaveRequest.__table__.c.created_at.default
    monkeypatch.setattr(created_at, "arg", lambda ctx: late_evening_utc)
    ravi = client.ids["ACM-002"]
    body = {"employee_id": ravi, "leave_type": "CL", "start_date": "2026-12-18",
            "end_date": "2026-12-18", "reason": "Family function"}  # fmt: skip
    created = client.post("/api/hr/leave/requests", json=body).json()
    latest = client.get("/api/hr/leave/requests", params={"employee_id": ravi}).json()
    assert created["applied_on"] == latest[0]["applied_on"] == "2026-12-12"


@pytest.mark.skipif(not ENV.get("GOOGLE_API_KEY"), reason="needs GOOGLE_API_KEY in .env")
def test_agent_handles_leave_then_inventory(api_url, client, inventree, monkeypatch):  # noqa: F811
    from livekit.agents import AgentSession

    from talkims.agents import primary
    from talkims.agents.providers import build_llm
    from talkims.models.hr import LeaveRequest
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
    speaker = {"employee_id": ravi, "name": "Ravi Kumar", "site": "Pune Site"}
    call = primary.Call(
        speaker=speaker,
        note="Voice recognition: the person speaking sounds like Ravi Kumar, Site "
        "supervisor at Pune Site, Acme Infra Pvt Ltd.",
    )

    async def conversation():
        async with AgentSession(llm=build_llm(get_worker_settings())) as session:
            await session.start(primary.PrimaryAgent(call))
            turns = []
            for text in [
                "How many leaves do I have left?",
                "I need leave from Monday to Wednesday.",
                "Casual leave. It's for a family function.",
                "Yes, please submit it.",
                "What's the status of my last leave request?",
                "Thanks. Also, how much cement do we have at Pune site?",
            ]:
                turns.append(_said(await session.run(user_input=text)))
            return turns

    balance, ask, details, confirm, status, cement = asyncio.run(conversation())

    assert balance[0][:2] == ["hr", "leave_balance"] and "9" in balance[1], balance
    assert "apply_for_leave" not in ask[0] + details[0], (ask, details)  # confirm first
    assert "Monday" in details[1] and "Wednesday" in details[1], details  # the summary
    assert confirm[0] == ["apply_for_leave"] and "LR-" in confirm[1], confirm
    assert "leave_requests" in status[0] and "ubmitted" in status[1], status
    assert "list_stock_items" in cement[0] and "420" in cement[1], cement  # inventory still works

    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    monday = today + timedelta(days=(7 - today.weekday()) % 7 or 7)
    with database._sessionmaker()() as db:
        saved = db.scalars(select(LeaveRequest).where(LeaveRequest.room == "test-room")).one()
        assert (saved.leave_type, saved.status, saved.days) == ("Casual leave", "Submitted", 3)
        assert (saved.start_date, saved.end_date) == (monday, monday + timedelta(days=2))
        assert str(saved.employee_id) == ravi and f"LR-{saved.number}" in confirm[1]
