"""Barge-in: job acceptance, Stop button and the T0–T4 probe, without LiveKit Cloud."""

import json

from livekit.agents.voice.events import (
    AgentFalseInterruptionEvent,
    AgentStateChangedEvent,
    UserStateChangedEvent,
)
from livekit.agents.voice.io import PlaybackFinishedEvent

from talkims.agents.bargein import BargeInProbe, interruption_options, stop_speech
from talkims.identity.room_tokens import accepted_session_kind
from talkims.platform.config import WorkerSettings


class FakeEmitter:
    def __init__(self):
        self.handlers: dict[str, list] = {}

    def on(self, name, fn=None):
        self.handlers.setdefault(name, []).append(fn)
        return fn

    def emit(self, name, ev):
        for fn in self.handlers.get(name, []):
            fn(ev)


class FakeSession(FakeEmitter):
    def __init__(self, interrupt_raises: bool = False):
        super().__init__()
        self.interrupts = 0
        self._raises = interrupt_raises

        class _Out:
            audio = FakeEmitter()

        self.output = _Out()

    def interrupt(self, force: bool = False):
        if self._raises:
            raise RuntimeError("uninterruptible")
        self.interrupts += 1


class FakeRoom:
    name = "talkims-test"


def _probe():
    session = FakeSession()
    probe = BargeInProbe(session, FakeRoom(), publish=False)
    probe.attach_audio_output()
    return session, probe


def _agent(session, old, new, at):
    session.emit(
        "agent_state_changed", AgentStateChangedEvent(old_state=old, new_state=new, created_at=at)
    )


def _user(session, new, at, onset=None):
    old = "listening" if new == "speaking" else "speaking"
    ev = UserStateChangedEvent(old_state=old, new_state=new, speech_timestamp=onset, created_at=at)
    session.emit("user_state_changed", ev)


def _records(caplog):
    return [
        json.loads(r.getMessage().removeprefix("barge-in "))
        for r in caplog.records
        if r.name == "talkims.bargein" and r.getMessage().startswith("barge-in ")
    ]


# --- job acceptance --------------------------------------------------------------------


def test_simulation_jobs_are_accepted_without_metadata():
    assert accepted_session_kind("", is_simulation=True) == "livekit_simulation"


def test_api_dispatched_jobs_are_accepted():
    meta = json.dumps({"session_kind": "anonymous_p1"})
    assert accepted_session_kind(meta, is_simulation=False) == "anonymous_p1"


def test_other_jobs_are_rejected():
    assert accepted_session_kind("", is_simulation=False) is None
    assert accepted_session_kind("not json", is_simulation=False) is None
    meta = json.dumps({"session_kind": "employee"})
    assert accepted_session_kind(meta, is_simulation=False) is None


# --- configuration ---------------------------------------------------------------------


def test_interruption_options_come_from_settings(monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", "x")
    monkeypatch.setenv("GOOGLE_API_KEY", "y")
    monkeypatch.setenv("TALKIMS_INTERRUPT_MODE", "adaptive")
    monkeypatch.setenv("TALKIMS_INTERRUPT_MIN_SPEECH_SECONDS", "0.4")
    opts = interruption_options(WorkerSettings())
    assert opts["mode"] == "adaptive"
    assert opts["min_duration"] == 0.4
    assert opts["resume_false_interruption"] is True
    assert "min_words" not in opts


def test_adaptive_interruption_is_the_default(monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", "x")
    monkeypatch.setenv("GOOGLE_API_KEY", "y")
    monkeypatch.delenv("TALKIMS_INTERRUPT_MODE", raising=False)
    assert interruption_options(WorkerSettings(_env_file=None))["mode"] == "adaptive"


# --- Stop button -----------------------------------------------------------------------


def test_stop_interrupts_the_current_reply():
    session = FakeSession()
    assert stop_speech(session) == "ok"
    assert session.interrupts == 1


def test_stop_on_uninterruptible_speech_reports_instead_of_failing():
    assert stop_speech(FakeSession(interrupt_raises=True)) == "uninterruptible"


def test_stop_episode_records_press_and_cancellation(caplog):
    caplog.set_level("INFO", logger="talkims.bargein")
    session, probe = _probe()
    _agent(session, "thinking", "speaking", 100.0)
    stop_speech(session, probe)
    session.output.audio.emit(
        "playback_finished", PlaybackFinishedEvent(playback_position=1.0, interrupted=True)
    )
    (rec,) = _records(caplog)
    assert rec["trigger"] == "stop_button" and rec["outcome"] == "stopped"
    assert rec["t2"] is not None and rec["t3"] is not None and rec["t3"] >= rec["t2"]


# --- voice interruption episodes -------------------------------------------------------


def test_voice_interruption_records_t0_to_t4(caplog):
    caplog.set_level("INFO", logger="talkims.bargein")
    session, _ = _probe()
    _agent(session, "thinking", "speaking", 10.0)
    _user(session, "speaking", at=12.065, onset=12.0)  # VAD fires 65 ms after onset
    _agent(session, "speaking", "listening", 12.3)  # min_duration reached: paused
    _agent(session, "listening", "thinking", 13.5)  # transcript arrived: new turn
    (rec,) = _records(caplog)
    assert rec["outcome"] == "interrupted"
    assert rec["t1_minus_t0"] == 65.0
    assert rec["t2_minus_t1"] == 235.0
    assert rec["t3_minus_t2"] == 0.0 and rec["t4_minus_t3"] == 0.0


def test_short_sound_below_threshold_is_ignored(caplog):
    caplog.set_level("INFO", logger="talkims.bargein")
    session, _ = _probe()
    _agent(session, "thinking", "speaking", 10.0)
    _user(session, "speaking", at=11.0, onset=10.95)
    _user(session, "listening", at=11.2)  # stopped before min_duration: agent kept talking
    (rec,) = _records(caplog)
    assert rec["outcome"] == "ignored" and rec["t2"] is None


def test_false_interruption_resumes(caplog):
    caplog.set_level("INFO", logger="talkims.bargein")
    session, _ = _probe()
    _agent(session, "thinking", "speaking", 10.0)
    _user(session, "speaking", at=11.0, onset=10.95)
    _agent(session, "speaking", "listening", 11.3)
    session.emit("agent_false_interruption", AgentFalseInterruptionEvent(resumed=True))
    (rec,) = _records(caplog)
    assert rec["outcome"] == "resumed"


def test_user_speech_while_agent_silent_is_not_an_episode(caplog):
    caplog.set_level("INFO", logger="talkims.bargein")
    session, _ = _probe()
    _agent(session, "initializing", "listening", 10.0)
    _user(session, "speaking", at=11.0, onset=10.9)
    _user(session, "listening", at=12.0)
    assert _records(caplog) == []
