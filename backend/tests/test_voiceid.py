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

    embed.calls = 0  # type: ignore[attr-defined]
    real = embed

    def counted(pcm):
        counted.calls += 1
        return real(pcm)

    counted.calls = 0
    monkeypatch.setattr(voiceid, "embed", counted)
    monkeypatch.setattr(voiceid, "model_id", lambda: "fake-model@1")
    return counted


def enrol(c, person_id, audio, language="English"):
    return c.post(
        f"/api/voices/people/{person_id}/samples",
        params={"language": language},
        content=audio,
        headers={"Content-Type": "application/octet-stream"},
    )


def identify(c, audio, **params):
    return c.post(
        "/api/voices/identify",
        params=params,
        content=audio,
        headers={"Content-Type": "application/octet-stream"},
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


def test_median_over_samples_so_more_samples_give_no_advantage(client, fake_model):  # noqa: F811
    ravi, meera = client.ids["ACM-002"], client.ids["ACM-003"]
    for hz in (200, 300, 400):  # Ravi: three samples, one of them close to the test voice
        enrol(client, ravi, tone(hz))
    for hz in (300, 300):
        enrol(client, meera, tone(hz))
    result = identify(client, tone(300))
    scores = {r["name"]: r["score"] for r in result["ranking"]}
    assert scores == {"Meera Iyer": 1.0, "Ravi Kumar": 0.0}  # best-sample would tie them
    assert result["match"]["name"] == "Meera Iyer"


def test_current_speaker_stays_while_their_voice_still_matches():
    import uuid

    ravi, meera = uuid.uuid4(), uuid.uuid4()

    def ranking(r, m):
        people = [("Ravi Kumar", ravi, r), ("Meera Iyer", meera, m)]
        scores = [
            voiceid.Score(
                employee_id=i,
                code="ACM-000",
                name=n,
                role=None,
                site=None,
                organisation="Acme",
                score=s,
                sample_language="Hindi",
            )
            for n, i, s in people
        ]
        return sorted(scores, key=lambda s: s.score, reverse=True)

    close = ranking(0.60, 0.63)  # neither clearly ahead
    assert voiceid.decide(close) is None  # a new call: no name
    assert voiceid.decide(close, current=ravi).name == "Ravi Kumar"  # Ravi was speaking: stays
    assert voiceid.decide(ranking(0.40, 0.80), current=ravi).name == "Meera Iyer"  # clear switch
    assert voiceid.decide(ranking(0.40, 0.45), current=ravi) is None  # Ravi gone, nobody else


def test_voiceprints_of_another_model_are_remade_once(client, fake_model):  # noqa: F811
    from sqlalchemy import update

    from talkims.models.voices import VoiceSample
    from talkims.platform import database

    ravi = client.ids["ACM-002"]
    enrol(client, ravi, tone(200))
    with database._sessionmaker()() as db:  # as if an older model had made it
        db.execute(update(VoiceSample).values(model="old-model@0", embedding=[0.0] * 255 + [1.0]))
        db.commit()

    fake_model.calls = 0
    assert identify(client, tone(200))["match"]["name"] == "Ravi Kumar"
    assert fake_model.calls == 2  # the test voice, and Ravi's sample from its kept audio
    with database._sessionmaker()() as db:
        assert db.scalars(select_models()).all() == ["fake-model@1"]

    fake_model.calls = 0
    identify(client, tone(200))
    assert fake_model.calls == 1  # already current: nothing remade


def select_models():
    from sqlalchemy import select

    from talkims.models.voices import VoiceSample

    return select(VoiceSample.model)


def test_turn_speech_is_only_this_turns_speech():
    import time

    from livekit.agents.voice.events import UserStateChangedEvent

    from talkims.agents import primary

    call = primary.Call()

    def hear(seconds, value):
        pcm = np.full(int(primary.RATE * seconds), value, np.int16).tobytes()
        call.audio += pcm
        call.heard += len(pcm)

    def vad(state, ago=0.0):
        old = "listening" if state == "speaking" else "speaking"
        stamp = time.time() - ago
        call.mark_speech(
            UserStateChangedEvent(old_state=old, new_state=state, speech_timestamp=stamp)
        )

    vad("speaking"), hear(3, 1), vad("listening")
    assert set(np.frombuffer(call.turn_speech(), np.int16)) == {1}  # the previous turn

    hear(1, 0)  # silence
    hear(0.5, 2)  # speech that VAD reports late, with a backdated start
    vad("speaking", ago=0.5), hear(1.5, 2), vad("listening")
    hear(1, 0)  # pause
    vad("speaking"), hear(1, 3), vad("listening")
    hear(0.5, 0)
    turn = np.frombuffer(call.turn_speech(), np.int16)
    assert set(turn) == {2, 3}  # no earlier turn, no silence
    assert abs(len(turn) - 3 * primary.RATE) < primary.RATE // 20

    vad("speaking"), hear(9, 4)  # a long turn, still going when the turn ends
    assert len(call.turn_speech()) == primary.KEEP_SECONDS * primary.RATE * 2
    assert call.turn_speech() == b""  # nothing said since


def test_agent_follows_whoever_is_speaking(monkeypatch):
    import asyncio
    import json
    from unittest import mock

    from livekit.agents import llm

    from talkims import router
    from talkims.agents import primary
    from talkims.agents.hr import HRAgent
    from talkims.agents.inventory import InventoryAgent

    room = mock.MagicMock()
    room.local_participant.set_attributes = mock.AsyncMock()
    monkeypatch.setattr(primary, "get_job_context", lambda: mock.MagicMock(room=room))

    async def stay(self, text):  # routing is tested in test_routing.py: here, no decision
        return router.Route(None, 0.0, error="not routed in this test")

    monkeypatch.setattr(primary.VoiceAgent, "_route", stay)

    def person(name, employee_id, site):
        return {
            "employee_id": employee_id,
            "name": name,
            "role": "Storekeeper",
            "site": site,
            "organisation": "Acme Infra Pvt Ltd",
            "score": 0.7,
        }

    ravi = person("Ravi Kumar", "e-ravi", "Pune Site")
    meera = person("Meera Iyer", "e-meera", "Chennai Site")
    answers: list[dict | None] = []
    asked: list[str | None] = []  # who the agent said was speaking, per identify

    async def identify(pcm, current):
        asked.append(current)
        return {"seconds": len(pcm) / 32000, "ranking": [], "match": answers.pop(0)}

    agent = primary.PrimaryAgent()
    monkeypatch.setattr(agent, "_identify", identify)
    posted = []

    async def fake_post(path, **kwargs):
        posted.append(kwargs["json"])

    monkeypatch.setattr(agent, "_post", fake_post)

    def turn(who, seconds=2.0, said="hello", on=agent):
        """The caller speaks for `seconds`; voice recognition answers `who`."""
        on.update_instructions = mock.AsyncMock()
        room.local_participant.set_attributes.reset_mock()
        call = on.call
        call.speech.append([call.heard, None])
        call.audio += bytes(int(primary.RATE * seconds) * 2)
        call.heard = call.heard + int(primary.RATE * seconds) * 2
        answers.append(who)
        ctx = llm.ChatContext.empty()

        async def run():
            await on.on_user_turn_completed(ctx, llm.ChatMessage(role="user", content=[said]))
            on._save_line("room-a", llm.ChatMessage(role="user", content=[said]))
            await asyncio.gather(*call.saving)

        asyncio.run(run())
        notes = " ".join(i.text_content for i in ctx.items)
        shown = room.local_participant.set_attributes.await_args
        return notes, (shown.args[0]["talkims.speaker"] if shown else None)

    # 1. Ravi speaks: recognised, greeted by name, shown in the app.
    notes, shown = turn(ravi)
    assert "Ravi Kumar" in notes and "Greet" in notes and json.loads(shown)["name"] == "Ravi Kumar"
    assert agent.call.speaker == ravi
    # 2. Ravi again: still Ravi, nothing new to tell anyone.
    assert turn(ravi) == ("", None) and asked[-1] == "e-ravi"
    # A short "haan" isn't enough to judge: no identify, Ravi stays.
    answers.clear()
    assert turn(None, seconds=0.8, said="haan") == ("", None) and agent.call.speaker == ravi
    assert len(asked) == 2
    answers.clear()
    # 3. Meera takes over: the agent switches, and never calls her Ravi.
    notes, shown = turn(meera)
    assert "Meera Iyer" in notes and "never Ravi Kumar" in notes
    assert json.loads(shown)["name"] == "Meera Iyer"
    instructions = agent.update_instructions.await_args.args[0]
    assert "Meera Iyer" in instructions and "Ravi Kumar" not in instructions
    assert "Chennai Site" in instructions
    # 5. The specialists share the same call, so they see Meera after a handoff...
    inventory, hr = InventoryAgent(agent.call), HRAgent(agent.call)
    assert inventory.call.speaker == hr.call.speaker == meera
    assert "Meera Iyer" in inventory.instructions
    # 4. ...and when an unknown voice speaks to the HR specialist, nobody is named any more.
    monkeypatch.setattr(hr, "_identify", identify)
    monkeypatch.setattr(hr, "_post", fake_post)
    notes, shown = turn(None, on=hr, said="who am I?")
    assert "don't know who is speaking" in notes and "Meera" in notes
    assert shown == "" and agent.call.speaker is None
    assert "Meera" not in hr.update_instructions.await_args.args[0]
    # 6. Each line is saved under whoever was speaking when it was said.
    assert [(p["text"], p["employee_id"]) for p in posted] == [
        ("hello", "e-ravi"),
        ("hello", "e-ravi"),
        ("haan", "e-ravi"),
        ("hello", "e-meera"),
        ("who am I?", None),
    ]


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
