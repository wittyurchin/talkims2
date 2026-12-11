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


def test_each_reply_gets_its_own_latency(monkeypatch):
    import json
    from unittest import mock

    from livekit.agents import llm
    from livekit.agents.voice.events import FunctionToolsExecutedEvent

    from talkims.agents import primary

    room = mock.MagicMock()
    room.local_participant.send_text = mock.AsyncMock()
    monkeypatch.setattr(primary, "get_job_context", lambda: mock.MagicMock(room=room))
    agent = primary.PrimaryAgent()
    call = agent.call

    def say(role, text, **metrics):
        agent._show_latency(llm.ChatMessage(role=role, content=[text], metrics=metrics))

    async def run():
        say("assistant", "Hello, this is TalkIMS.", tts_node_ttfb=0.2)  # greeting: no user turn
        call.recognition = 0.05  # on_user_turn_completed timed the voice recognition
        say("user", "How much cement?", end_of_turn_delay=0.5, transcription_delay=0.1)
        fnc = llm.FunctionCall(call_id="c1", name="check_stock", arguments="{}", created_at=10.0)
        out = llm.FunctionCallOutput(call_id="c1", name="check_stock", output="420", is_error=False,
                                     created_at=10.08)  # fmt: skip
        agent._time_tools(
            FunctionToolsExecutedEvent(function_calls=[fnc], function_call_outputs=[out])
        )
        say("assistant", "420 bags.", e2e_latency=1.4, llm_node_ttft=0.6, tts_node_ttfb=0.2)
        # a specialist's reply after its own tool: LiveKit gives the timestamps, not e2e_latency
        say("user", "And steel?", stopped_speaking_at=100.0)
        say("assistant", "18.5 tonnes.", started_speaking_at=102.25)
        await asyncio.gather(*call.saving)

    asyncio.run(run())
    calls = room.local_participant.send_text.call_args_list
    assert all(c.kwargs["topic"] == "talkims.latency" for c in calls)
    sent = [json.loads(c.args[0]) for c in calls]
    greeting, reply, specialist = sent
    assert specialist["response_start"] == 2.25 and "stopped_at" not in specialist
    assert greeting["response_start"] is None and "stt" not in greeting  # shown as —
    assert (reply["response_start"], reply["end_of_turn"], reply["stt"]) == (1.4, 0.5, 0.1)
    assert (reply["recognition"], reply["llm_ttft"], reply["tts_ttfb"]) == (0.05, 0.6, 0.2)
    [tool] = reply["tools"]
    assert tool["name"] == "check_stock" and abs(tool["seconds"] - 0.08) < 1e-9
