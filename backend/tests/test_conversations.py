"""Call transcripts: stored line by line, read back grouped per call."""

import asyncio

from test_identity import client, db_name  # noqa: F401  (shared fixtures)


def line(room, role, text, at, employee_id=None):
    return {"room": room, "role": role, "text": text, "employee_id": employee_id, "spoken_at": at}


def test_lines_are_grouped_per_call_newest_first(client):  # noqa: F811
    ravi = client.ids["ACM-002"]
    for body in [
        line("room-a", "assistant", "Hello, this is TalkIMS.", "2026-12-11T10:00:00Z"),
        line("room-a", "user", "Hi, it's me.", "2026-12-11T10:00:05Z", ravi),
        line("room-b", "user", "Kya haal hai?", "2026-12-11T11:00:00Z"),
    ]:
        assert client.post("/api/conversations", json=body).status_code == 204

    calls = client.get("/api/conversations").json()
    assert [c["room"] for c in calls] == ["room-b", "room-a"]
    assert [(x["role"], x["employee"]) for x in calls[1]["lines"]] == [
        ("assistant", None),
        ("user", "Ravi Kumar"),
    ]
    assert (
        client.post(
            "/api/conversations", json=line("r", "system", "x", "2026-12-11T10:00:00Z")
        ).status_code
        == 422
    )


def test_agent_saves_caller_and_agent_lines(monkeypatch):
    from livekit.agents import llm

    from talkims.agents import primary

    agent = primary.PrimaryAgent()
    agent.call.speaker = {"employee_id": "e-1", "name": "Ravi Kumar"}
    posted = []

    async def fake_post(path, **kwargs):
        posted.append((path, kwargs["json"]))

    monkeypatch.setattr(agent, "_post", fake_post)

    async def run():
        agent._save_line("room-a", llm.ChatMessage(role="user", content=["Namaste"]))
        agent._save_line("room-a", llm.ChatMessage(role="system", content=["note"]))  # skipped
        await asyncio.gather(*agent.call.saving)

    asyncio.run(run())
    assert [(p, j["role"], j["text"], j["employee_id"]) for p, j in posted] == [
        ("/api/conversations", "user", "Namaste", "e-1")
    ]
