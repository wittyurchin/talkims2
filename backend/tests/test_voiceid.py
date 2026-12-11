"""Voices: enrol samples, identify a speaker. Uses the identity test database fixtures."""

import shutil
import subprocess
import wave

import numpy as np
import pytest
from test_identity import client, db_name  # noqa: F401  (shared fixtures)

from talkims import voiceid


def tone(hz: float, seconds: float = 2.0) -> bytes:
    t = np.arange(int(voiceid.RATE * seconds)) / voiceid.RATE
    return (np.sin(2 * np.pi * hz * t) * 8000).astype(np.int16).tobytes()


@pytest.fixture
def fake_model(monkeypatch):
    """Stand-in voiceprint: the tone's pitch picks the direction of the vector."""

    def embed(pcm):
        samples = np.frombuffer(pcm, np.int16).astype(np.float32)
        peak = int(np.argmax(np.abs(np.fft.rfft(samples))[:4000]))
        v = np.zeros(256, np.float32)
        v[peak % 256] = 1.0
        return v, len(samples) / voiceid.RATE

    monkeypatch.setattr(voiceid, "embed", embed)


def enrol(c, person_id, audio, language="English"):
    return c.post(
        f"/api/voices/people/{person_id}/samples",
        params={"language": language},
        content=audio,
        headers={"Content-Type": "application/octet-stream"},
    )


def identify(c, audio):
    return c.post(
        "/api/voices/identify", content=audio, headers={"Content-Type": "application/octet-stream"}
    ).json()


def test_enrol_identify_replay_delete(client, fake_model):  # noqa: F811
    ravi, meera = client.ids["ACM-002"], client.ids["ACM-003"]
    sample = enrol(client, ravi, tone(200), "Hindi").json()
    enrol(client, meera, tone(400))

    result = identify(client, tone(200))
    assert result["match"]["name"] == "Ravi Kumar"
    assert result["match"]["sample_language"] == "Hindi"
    assert [r["name"] for r in result["ranking"]] == ["Ravi Kumar", "Meera Iyer"]

    wav = client.get(f"/api/voices/samples/{sample['id']}/audio")
    assert wav.headers["content-type"] == "audio/wav" and wav.content[:4] == b"RIFF"

    assert client.delete(f"/api/voices/samples/{sample['id']}").status_code == 204
    assert identify(client, tone(200))["match"] is None  # Ravi has no samples left


def test_unclear_match_gives_no_name(client, fake_model):  # noqa: F811
    enrol(client, client.ids["ACM-002"], tone(200))
    assert identify(client, tone(300))["match"] is None  # nobody close


def test_add_person_then_enrol(client, fake_model):  # noqa: F811
    overview = client.get("/api/voices").json()
    role = overview["roles"][0]
    person = client.post("/api/voices/people", json={"name": "Asha  Verma", "role_id": role["id"]})
    assert person.json()["name"] == "Asha Verma" and person.json()["role"] == role["name"]
    enrol(client, person.json()["id"], tone(250))
    names = [p["name"] for p in client.get("/api/voices").json()["people"]]
    assert "Asha Verma" in names


def test_too_little_speech_is_rejected(client):  # noqa: F811
    silence = bytes(voiceid.RATE * 2 * 3)
    r = enrol(client, client.ids["ACM-002"], silence)
    assert r.status_code == 422


def say(voice: str, text: str, tmp_path) -> bytes:
    out = tmp_path / f"{voice}-{abs(hash(text))}.wav"
    subprocess.run(
        ["say", "-v", voice, "-o", str(out), "--data-format=LEI16@16000", text], check=True
    )
    with wave.open(str(out)) as w:
        return w.readframes(w.getnframes())


@pytest.mark.skipif(
    not shutil.which("say") or not voiceid.MODEL.exists(), reason="needs macOS voices + model"
)
def test_real_model_tells_synthetic_voices_apart(client, tmp_path):  # noqa: F811
    """The real WeSpeaker model, on macOS synthetic voices (real voices are tested by hand)."""
    voices = {"ACM-001": "Samantha", "ACM-002": "Rishi", "ACM-003": "Karen", "ACM-004": "Daniel"}
    enrolment = [
        "Good morning, I am checking the stock levels at the site today.",
        "Please tell me how many cement bags arrived this week.",
    ]
    for code, voice in voices.items():
        for text in enrolment:
            assert enrol(client, client.ids[code], say(voice, text, tmp_path)).status_code == 200

    test = "Can you raise a material request for two hundred steel bars for tomorrow?"
    for code, voice in voices.items():
        result = identify(client, say(voice, test, tmp_path))
        top = result["ranking"][0]
        assert top["employee_id"] == client.ids[code], (voice, result["ranking"])


def test_agent_greets_a_recognised_voice_by_name(monkeypatch):
    import asyncio
    from unittest import mock

    from livekit.agents import llm

    from talkims.agents import primary

    room = mock.MagicMock()
    room.local_participant.set_attributes = mock.AsyncMock()
    monkeypatch.setattr(primary, "get_job_context", lambda: mock.MagicMock(room=room))
    agent = primary.PrimaryAgent()
    agent.call.audio = bytearray(primary.RATE * 2 * 3)
    match = {
        "name": "Ravi Kumar",
        "role": "Site supervisor",
        "site": "Pune Site",
        "organisation": "Acme Infra Pvt Ltd",
        "score": 0.71,
    }
    monkeypatch.setattr(agent, "_identify", mock.AsyncMock(return_value=match))
    monkeypatch.setattr(agent, "update_instructions", mock.AsyncMock())

    ctx = llm.ChatContext.empty()
    turn = agent.on_user_turn_completed
    asyncio.run(turn(ctx, llm.ChatMessage(role="user", content=["hi"])))
    note = ctx.items[-1].text_content
    assert "Ravi Kumar" in note and "Pune Site" in note
    room.local_participant.set_attributes.assert_awaited_once()

    # Recognised once per call: later turns don't ask again.
    asyncio.run(turn(ctx, llm.ChatMessage(role="user", content=["ok"])))
    agent._identify.assert_awaited_once()


def test_delete_person_removes_samples_and_sessions(client, fake_model):  # noqa: F811
    from test_identity import login

    ravi = client.ids["ACM-002"]
    enrol(client, ravi, tone(200))
    assert login(client, "ACM-002").status_code == 200  # leaves a sign-in session behind
    client.post(
        "/api/conversations",
        json={
            "room": "r",
            "role": "user",
            "text": "hi",
            "employee_id": ravi,
            "spoken_at": "2026-12-11T10:00:00Z",
        },
    )
    assert client.delete(f"/api/voices/people/{ravi}").status_code == 204
    assert "Ravi Kumar" not in [p["name"] for p in client.get("/api/voices").json()["people"]]
    assert identify(client, tone(200))["ranking"] == []
    line = client.get("/api/conversations").json()[0]["lines"][0]
    assert line["text"] == "hi" and line["employee"] is None  # transcript kept, unnamed


def test_sample_needs_a_language(client, fake_model):  # noqa: F811
    ravi = client.ids["ACM-002"]
    no_param = client.post(
        f"/api/voices/people/{ravi}/samples",
        content=tone(200),
        headers={"Content-Type": "application/octet-stream"},
    )
    assert no_param.status_code == 422
    assert enrol(client, ravi, tone(200), "  ").status_code == 422
    assert enrol(client, ravi, tone(200), " Hindi ").json()["language"] == "Hindi"


def test_at_most_five_samples_per_person(client, fake_model):  # noqa: F811
    ravi = client.ids["ACM-002"]
    for hz in (200, 210, 220, 230, 240):
        assert enrol(client, ravi, tone(hz)).status_code == 200
    assert enrol(client, ravi, tone(250)).status_code == 409
    assert client.get("/api/voices").json()["max_samples"] == 5


def test_reply_language_follows_the_script():
    from talkims.agents.primary import reply_language

    assert reply_language("Sure, I can help.", None) == "en-IN"
    assert reply_language("OK, आपकी छुट्टी 3 दिन है", None) == "hi-IN"
    assert reply_language("तुमची रजा मंजूर झाली", "mr-IN") == "mr-IN"  # Devanagari, Marathi caller
    assert reply_language("તમારી રજા મંજૂર છે", "hi-IN") == "gu-IN"
    assert reply_language("உங்கள் விடுப்பு", None) == "ta-IN"
    assert reply_language("আপনার ছুটি", None) == "bn-IN"
