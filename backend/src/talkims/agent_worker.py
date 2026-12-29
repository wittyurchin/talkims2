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
import os

import aiohttp
from livekit import rtc
from livekit.agents import (
    NOT_GIVEN,
    AgentServer,
    AgentSession,
    JobContext,
    JobProcess,
    cli,
    room_io,
)
from livekit.agents.metrics import LLMMetrics
from livekit.agents.voice.events import (
    AgentStateChangedEvent,
    CloseEvent,
    ErrorEvent,
    MetricsCollectedEvent,
    UserInputTranscribedEvent,
)
from livekit.plugins import noise_cancellation, silero

from talkims import agent_voices, colleagues
from talkims.agents.bargein import BargeInProbe, aec_warmup, interruption_options, stop_speech
from talkims.agents.ending import SILENCE_SECONDS, SilenceWatch
from talkims.agents.primary import Call, PrimaryAgent
from talkims.agents.providers import build_llm, build_stt, build_tts, describe
from talkims.identity.room_tokens import accepted_session_kind
from talkims.platform.config import get_worker_settings

logger = logging.getLogger("talkims.worker")

RPC_INTERRUPT = "talkims.interrupt"
RPC_AGENT_VOICES = "talkims.agent_voices"

settings = get_worker_settings()


async def read_setup() -> None:
    """The colleagues' names and the language model as set on the Setup page, for this call.
    If the api doesn't answer, the call goes ahead with what this process already has."""
    url = f"{settings.talkims_api_url}/api/setup"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as http:
            async with http.get(url) as r:
                setup = await r.json()
        colleagues.use({c: v["name"] for c, v in setup["colleagues"].items()})
        settings.use_model(setup["llm"]["model"])
    except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError) as e:
        logger.warning("setup not applied (%s): using %s", e, describe(settings))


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
    # Health-check port: the one the dev launcher assigns (PORT), so it can see the worker
    # is up; LiveKit's usual 8081 otherwise (Docker, production).
    port=int(os.environ.get("PORT", "8081")),
)


@server.rtc_session(agent_name=settings.talkims_agent_name)
async def entrypoint(ctx: JobContext) -> None:
    is_simulation = ctx.simulation_context() is not None
    session_kind = accepted_session_kind(ctx.job.metadata, is_simulation=is_simulation)
    if session_kind is None:
        # P1 only issues anonymous sessions. Anything else was not dispatched by our API.
        logger.warning("rejecting job %s: unexpected dispatch metadata", ctx.job.id)
        return

    job_meta = json.loads(ctx.job.metadata or "{}")  # JSON, checked by accepted_session_kind
    await read_setup()  # before any agent introduces itself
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
        # After this much silence the caller is "away": check in, then hang up (ending.py).
        user_away_timeout=SILENCE_SECONDS,
    )
    SilenceWatch(session)
    probe = BargeInProbe(session, ctx.room, publish=settings.talkims_bargein_diagnostics)

    @session.on("user_input_transcribed")
    def _on_transcript(ev: UserInputTranscribedEvent) -> None:
        if ev.is_final:
            logger.info("user transcript (final): %d chars", len(ev.transcript))

    @session.on("agent_state_changed")
    def _on_state(ev: AgentStateChangedEvent) -> None:
        # INFO so barge-in latency can be read from the log (speaking -> listening).
        logger.info("agent state %s -> %s", ev.old_state, ev.new_state)

    @session.on("metrics_collected")
    def _on_metrics(ev: MetricsCollectedEvent) -> None:
        # Every LLM request, including ones that only call a tool (the latency panel shows
        # just the request that wrote the reply), so a slow model turn shows in the log.
        m = ev.metrics
        if isinstance(m, LLMMetrics):
            logger.info(
                "llm request: first token %.2f s, done %.2f s, %d tokens",
                m.ttft,
                m.duration,
                m.completion_tokens,
            )

    @session.on("error")
    def _on_error(ev: ErrorEvent) -> None:
        logger.error("session error from %s: %s", type(ev.source).__name__, ev.error)

    @session.on("close")
    def _on_close(ev: CloseEvent) -> None:
        logger.info("session closed room=%s reason=%s", ctx.room.name, ev.reason)

    async def _handle_interrupt(data: rtc.RpcInvocationData) -> str:
        # Stop-button control from the browser. Only participants of this room can call it.
        logger.info("interrupt requested by %s", data.caller_identity)
        return stop_speech(session, probe)

    async def _handle_agent_voices(data: rtc.RpcInvocationData) -> str:
        # Voice picker on the Talk page: {agent: person}. Unknown agents or people are
        # dropped (that agent keeps its default); each agent uses it from its next reply.
        call = session.current_agent.call
        call.picks = agent_voices.valid(json.loads(data.payload))
        logger.info("agent voices set by %s: %s", data.caller_identity, call.picks)
        return json.dumps(call.picks)

    await session.start(
        # The voices picked on the Talk page before the call (sent with the session request).
        agent=PrimaryAgent(Call(picks=agent_voices.valid(job_meta.get("agent_voices")))),
        room=ctx.room,
        room_options=room_io.RoomOptions(
            # Only standard (browser) participants are listened to. A simulation's caller
            # joins as LiveKit's simulator, so it keeps the SDK's default kinds.
            participant_kinds=NOT_GIVEN
            if is_simulation
            else [rtc.ParticipantKind.PARTICIPANT_KIND_STANDARD],
            close_on_disconnect=True,
            delete_room_on_close=True,
            # LiveKit Cloud background voice cancellation: removes other people's voices
            # and room noise before VAD and STT hear the caller (no phantom transcripts).
            audio_input=room_io.AudioInputOptions(noise_cancellation=noise_cancellation.BVC()),
        ),
        # LiveKit Cloud observability (audio, transcript, traces, logs). Full recording
        # in development; TALKIMS_SESSION_RECORDING=false turns it all off.
        record=settings.talkims_session_recording,
    )

    # session.start() connects to the room; the local participant only exists after that.
    ctx.room.local_participant.register_rpc_method(RPC_INTERRUPT, _handle_interrupt)
    ctx.room.local_participant.register_rpc_method(RPC_AGENT_VOICES, _handle_agent_voices)
    probe.attach_audio_output()


if __name__ == "__main__":
    cli.run_app(server)
