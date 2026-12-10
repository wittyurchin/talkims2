"""Barge-in (interruption) configuration and instrumentation for the agent worker.

Timeline of one interruption "episode" (all times are Unix seconds, so a client on the
same machine can line them up with its own measurements; deltas use the same clock):

    T0  user speech onset, as estimated by the VAD (backdated start of speech)
    T1  VAD reports user speech while the agent is speaking (possible overlap)
    T2  interruption accepted (VAD: min_duration reached; adaptive: detector verdict;
        Stop button: RPC received)
    T3  agent speech handle interrupted / paused
    T4  worker stops feeding agent audio to the published track

T5 (audible silence) can only be observed by the listener, so the client measures it.
Each finished episode is logged and, when diagnostics are on, published to the room
on the ``talkims.bargein`` data topic so a client can join the two halves.

Only public LiveKit Agents APIs are used: session events and the audio output's
``playback_finished`` event. Nothing here changes interruption behaviour.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import asdict, dataclass, field
from typing import Literal

from livekit import rtc
from livekit.agents import AgentSession
from livekit.agents.voice.events import (
    AgentFalseInterruptionEvent,
    AgentStateChangedEvent,
    SpeechCreatedEvent,
    UserInputTranscribedEvent,
    UserStateChangedEvent,
)
from livekit.agents.voice.io import PlaybackFinishedEvent

from talkims.platform.config import WorkerSettings

logger = logging.getLogger("talkims.bargein")

DATA_TOPIC = "talkims.bargein"

Outcome = Literal["interrupted", "resumed", "ignored", "stopped"]


def interruption_options(settings: WorkerSettings) -> dict:
    """TurnHandlingOptions['interruption'] built from settings (one place to tune)."""
    opts: dict = {
        "enabled": True,
        "mode": settings.talkims_interrupt_mode,
        "min_duration": settings.talkims_interrupt_min_speech_seconds,
        # A pause with no words after it (cough, door, echo) resumes the agent.
        "resume_false_interruption": True,
        "false_interruption_timeout": settings.talkims_false_interruption_timeout_seconds,
    }
    if settings.talkims_interrupt_min_words:
        opts["min_words"] = settings.talkims_interrupt_min_words
    return opts


def aec_warmup(settings: WorkerSettings) -> float | None:
    """AgentSession(aec_warmup_duration=...): None disables the warmup block."""
    return settings.talkims_aec_warmup_seconds or None


def stop_speech(session: AgentSession, probe: BargeInProbe | None = None) -> str:
    """Stop button: cancel the agent's current reply.

    session.interrupt() interrupts the speech handle, which clears the audio output's
    queue, so the cancelled reply stops being published and cannot resume. It cancels
    speech only. P1 has no tools; once business tools exist, a confirmed write already
    running in the gateway must finish and report its outcome, never be abandoned
    half-way, and an unconfirmed write must stay unexecuted.
    """
    if probe is not None:
        probe.stop_requested()
    try:
        session.interrupt()
    except RuntimeError as e:  # the current speech is marked uninterruptible
        logger.warning("stop ignored: %s", e)
        return "uninterruptible"
    return "ok"


@dataclass
class Episode:
    room: str
    episode: int
    speech_id: str | None
    trigger: Literal["voice", "stop_button"]
    t0: float | None = None
    t1: float | None = None
    t2: float | None = None
    t3: float | None = None
    t4: float | None = None
    outcome: Outcome | None = None
    transcript_chars: int | None = None
    notes: list[str] = field(default_factory=list)

    def deltas_ms(self) -> dict[str, float | None]:
        def d(a: float | None, b: float | None) -> float | None:
            return None if a is None or b is None else round((b - a) * 1000, 1)

        return {
            "t1_minus_t0": d(self.t0, self.t1),
            "t2_minus_t1": d(self.t1, self.t2),
            "t3_minus_t2": d(self.t2, self.t3),
            "t4_minus_t3": d(self.t3, self.t4),
            "t4_minus_t0": d(self.t0, self.t4),
        }


class BargeInProbe:
    """Collects T0–T4 for each interruption episode from public session events."""

    def __init__(self, session: AgentSession, room: rtc.Room, *, publish: bool) -> None:
        self._session = session
        self._room = room
        self._publish = publish
        self._agent_state = "initializing"
        self._current_speech_id: str | None = None
        self._episode: Episode | None = None
        self._count = 0
        self._tasks: set[asyncio.Task] = set()

        session.on("user_state_changed", self._on_user_state)
        session.on("agent_state_changed", self._on_agent_state)
        session.on("overlapping_speech", self._on_overlap)
        session.on("agent_false_interruption", self._on_false_interruption)
        session.on("speech_created", self._on_speech_created)
        session.on("user_input_transcribed", self._on_transcript)

    def attach_audio_output(self) -> None:
        """Call after session.start(): the room audio output exists only then."""
        out = self._session.output.audio
        if out is not None:
            out.on("playback_finished", self._on_playback_finished)

    # --- episode lifecycle -------------------------------------------------------

    def _open(self, trigger: Literal["voice", "stop_button"]) -> Episode:
        self._count += 1
        self._episode = Episode(
            room=self._room.name,
            episode=self._count,
            speech_id=self._current_speech_id,
            trigger=trigger,
        )
        return self._episode

    def _close(self, outcome: Outcome) -> None:
        ep = self._episode
        if ep is None:
            return
        self._episode = None
        ep.outcome = outcome
        record = {**asdict(ep), **ep.deltas_ms()}
        logger.info("barge-in %s", json.dumps(record))
        if self._publish:
            task = asyncio.create_task(self._send(record))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _send(self, record: dict) -> None:
        try:
            await self._room.local_participant.publish_data(
                json.dumps(record), topic=DATA_TOPIC, reliable=True
            )
        except Exception as e:  # diagnostics must never break the session
            logger.debug("could not publish barge-in record: %s", e)

    # --- hooks -------------------------------------------------------------------

    def stop_requested(self) -> None:
        """Stop button RPC received (T2 for a stop episode)."""
        now = time.time()
        if self._episode is not None and self._episode.outcome is None:
            self._episode.notes.append("stop pressed during voice episode")
            self._close("interrupted")
        ep = self._open("stop_button")
        ep.t2 = now

    def _on_speech_created(self, ev: SpeechCreatedEvent) -> None:
        self._current_speech_id = ev.speech_handle.id

    def _on_user_state(self, ev: UserStateChangedEvent) -> None:
        if ev.new_state == "listening":
            # user went quiet without the agent ever pausing: below the threshold
            ep = self._episode
            if ep is not None and ep.trigger == "voice" and ep.t2 is None:
                self._close("ignored")
            return
        if ev.new_state != "speaking" or self._agent_state != "speaking":
            return
        if self._episode is not None:
            return
        ep = self._open("voice")
        ep.t1 = ev.created_at
        ep.t0 = ev.speech_timestamp or ev.created_at

    def _on_overlap(self, ev) -> None:  # OverlappingSpeechEvent (adaptive mode only)
        ep = self._episode
        if ep is None:
            return
        if ev.is_interruption and ep.t2 is None:
            ep.t2 = ev.detected_at
            ep.notes.append("adaptive: interruption")
        elif not ev.is_interruption:
            verdict = "agent ended" if ev.agent_ended else "backchannel"
            ep.notes.append(f"adaptive: {verdict}")

    def _on_agent_state(self, ev: AgentStateChangedEvent) -> None:
        old, self._agent_state = self._agent_state, ev.new_state
        ep = self._episode
        if ep is None:
            return
        if old == "speaking" and ev.new_state == "listening" and ep.t3 is None:
            # VAD mode: the pause happens in the same call that accepts the interruption,
            # and pausing is what stops audio being fed to the track.
            now = ev.created_at
            ep.t2 = ep.t2 or now
            ep.t3 = now
            ep.t4 = ep.t4 or now
        elif ev.new_state == "speaking" and old == "listening" and ep.t3 is not None:
            # spoke again without a new turn: false-interruption resume (closed below)
            pass
        elif ev.new_state == "thinking" and ep.outcome is None and ep.trigger == "voice":
            self._close("interrupted")

    def _on_playback_finished(self, ev: PlaybackFinishedEvent) -> None:
        ep = self._episode
        if ep is None or not ev.interrupted:
            return
        now = time.time()
        ep.t3 = ep.t3 or now
        ep.t4 = ep.t4 or now
        ep.notes.append(f"speech handle interrupted at +{round((now - (ep.t2 or now)) * 1000)}ms")
        if ep.trigger == "stop_button":
            self._close("stopped")

    def _on_false_interruption(self, ev: AgentFalseInterruptionEvent) -> None:
        if self._episode is not None:
            self._close("resumed" if ev.resumed else "interrupted")

    def _on_transcript(self, ev: UserInputTranscribedEvent) -> None:
        if ev.is_final and self._episode is not None:
            self._episode.transcript_chars = len(ev.transcript)
