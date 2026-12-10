"""TalkIMS agent worker process (LiveKit Agents, Python).

Connects outbound to LiveKit Cloud, registers under TALKIMS_AGENT_NAME for explicit
dispatch only, and runs one AgentSession per dispatched room.

Run:
    python -m talkims.agent_worker dev     # local development (auto-reload)
    python -m talkims.agent_worker start   # production mode
"""

from __future__ import annotations

import json
import logging

from livekit import rtc
from livekit.agents import (
    AgentServer,
    AgentSession,
    JobContext,
    JobProcess,
    cli,
    room_io,
)
from livekit.agents.voice.events import (
    AgentStateChangedEvent,
    CloseEvent,
    ErrorEvent,
    UserInputTranscribedEvent,
)
from livekit.plugins import silero

from talkims.agents.bargein import BargeInProbe, aec_warmup, interruption_options
from talkims.agents.primary import PrimaryAgent
from talkims.agents.providers import build_llm, build_stt, build_tts, describe
from talkims.identity.room_tokens import SESSION_KIND_ANONYMOUS
from talkims.platform.config import get_worker_settings

logger = logging.getLogger("talkims.worker")

RPC_INTERRUPT = "talkims.interrupt"

settings = get_worker_settings()


def prewarm(proc: JobProcess) -> None:
    # VAD drives barge-in (interrupting the agent by speaking) independently of STT.
    proc.userdata["vad"] = silero.VAD.load()


server = AgentServer(
    setup_fnc=prewarm,
    ws_url=settings.livekit_url,
    api_key=settings.livekit_api_key.get_secret_value(),
    api_secret=settings.livekit_api_secret.get_secret_value(),
    initialize_process_timeout=30.0,
    shutdown_process_timeout=15.0,
    num_idle_processes=1,
)


def _parse_dispatch_metadata(raw: str | None) -> dict:
    try:
        data = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


@server.rtc_session(agent_name=settings.talkims_agent_name)
async def entrypoint(ctx: JobContext) -> None:
    meta = _parse_dispatch_metadata(ctx.job.metadata)
    session_kind = meta.get("session_kind")
    if session_kind != SESSION_KIND_ANONYMOUS:
        # P1 only issues anonymous sessions. Anything else was not dispatched by our API.
        logger.warning("rejecting job %s: unexpected session_kind=%r", ctx.job.id, session_kind)
        return

    ctx.log_context_fields = {"room": ctx.room.name, "session_kind": session_kind}
    logger.info("job accepted room=%s providers: %s", ctx.room.name, describe(settings))

    session = AgentSession(
        stt=build_stt(settings),
        llm=build_llm(settings),
        tts=build_tts(settings),
        vad=ctx.proc.userdata["vad"],
        turn_handling={
            # Sarvam realtime STT ends the turn (server-side VAD endpointing).
            "turn_detection": "stt",
            # Barge-in: see talkims.agents.bargein and the TALKIMS_INTERRUPT_* settings.
            "interruption": interruption_options(settings),
        },
        aec_warmup_duration=aec_warmup(settings),
    )
    probe = BargeInProbe(session, ctx.room, publish=settings.talkims_bargein_diagnostics)

    @session.on("user_input_transcribed")
    def _on_transcript(ev: UserInputTranscribedEvent) -> None:
        if ev.is_final:
            logger.info("user transcript (final): %d chars", len(ev.transcript))

    @session.on("agent_state_changed")
    def _on_state(ev: AgentStateChangedEvent) -> None:
        # INFO so barge-in latency can be read from the log (speaking -> listening).
        logger.info("agent state %s -> %s", ev.old_state, ev.new_state)

    @session.on("error")
    def _on_error(ev: ErrorEvent) -> None:
        logger.error("session error from %s: %s", type(ev.source).__name__, ev.error)

    @session.on("close")
    def _on_close(ev: CloseEvent) -> None:
        logger.info("session closed room=%s reason=%s", ctx.room.name, ev.reason)

    async def _handle_interrupt(data: rtc.RpcInvocationData) -> str:
        # Stop-button control from the browser. Only participants of this room can call it.
        # Interrupting cancels speech generation and playback only. P1 has no tools; when
        # business tools arrive, a confirmed write already running in the gateway must be
        # allowed to finish and its outcome reported, never silently abandoned.
        logger.info("interrupt requested by %s", data.caller_identity)
        probe.stop_requested()
        try:
            session.interrupt()
        except RuntimeError as e:  # current speech is marked uninterruptible
            logger.warning("stop ignored: %s", e)
            return "uninterruptible"
        return "ok"

    await session.start(
        agent=PrimaryAgent(),
        room=ctx.room,
        room_options=room_io.RoomOptions(
            # Only standard (browser) participants are listened to.
            participant_kinds=[rtc.ParticipantKind.PARTICIPANT_KIND_STANDARD],
            close_on_disconnect=True,
            delete_room_on_close=True,
        ),
        # LiveKit Cloud observability (audio, transcript, traces, logs). Full recording
        # in development; TALKIMS_SESSION_RECORDING=false turns it all off.
        record=settings.talkims_session_recording,
    )

    # session.start() connects to the room; the local participant only exists after that.
    ctx.room.local_participant.register_rpc_method(RPC_INTERRUPT, _handle_interrupt)
    probe.attach_audio_output()


if __name__ == "__main__":
    cli.run_app(server)
