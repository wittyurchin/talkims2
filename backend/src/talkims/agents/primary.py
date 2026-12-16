"""The TalkIMS colleagues' shared behaviour, and the general colleague (Maya by default).

Every colleague is a VoiceAgent for one capability (general, inventory, hr) with its own
name and voice (talkims.colleagues, talkims.agent_voices). At the end of every turn, two
things happen at once:
- voice recognition: the turn's speech (cut out by the session's VAD from a copy of the
  audio going to speech-to-text) goes to the api's /api/voices/identify, and the LLM is
  told whenever the person speaking changes. Familiarity, not sign-in.
- routing (talkims.router): a small LLM decides who answers. If it's another colleague,
  the turn is handed straight to them (LiveKit's update_agent): no colleague decides
  handoffs, and none goes through the general colleague.
All colleagues share the call's state (Call).
A recognised employee's memory of earlier calls (agents.memory) is part of the
speaker note, so every colleague has it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime

import aiohttp
from livekit import rtc
from livekit.agents import (
    NOT_GIVEN,
    Agent,
    StopResponse,
    ToolError,
    function_tool,
    get_job_context,
    llm,
    stt,
)
from livekit.agents.voice.events import FunctionToolsExecutedEvent, UserStateChangedEvent

from talkims import agent_voices, colleagues, router
from talkims.agents.ending import end_call_tool
from talkims.agents.memory import earlier_calls_text, memory_note
from talkims.platform.config import get_worker_settings

logger = logging.getLogger("talkims.voice")
RATE = 16000
KEEP_SECONDS = 6  # at most this much of a turn's speech (its end) is used to recognise the voice
MIN_SECONDS = 1.5  # a turn with less speech says too little: the recognised speaker stays
BUFFER_SECONDS = 20  # of the caller's audio kept, to cut each turn's speech from

# Unicode block of an Indian script -> Sarvam voice language. Devanagari is shared by
# Hindi and Marathi, so it follows what the caller last spoke (see reply_language).
SCRIPTS = [
    (0x0900, 0x097F, "hi-IN"),
    (0x0980, 0x09FF, "bn-IN"),
    (0x0A00, 0x0A7F, "pa-IN"),
    (0x0A80, 0x0AFF, "gu-IN"),
    (0x0B00, 0x0B7F, "od-IN"),
    (0x0B80, 0x0BFF, "ta-IN"),
    (0x0C00, 0x0C7F, "te-IN"),
    (0x0C80, 0x0CFF, "kn-IN"),
    (0x0D00, 0x0D7F, "ml-IN"),
]
DEVANAGARI_LANGUAGES = {"hi-IN", "mr-IN"}


def reply_language(text: str, caller_language: str | None) -> str:
    """The voice language for a reply, from the script it is written in."""
    for ch in text:
        for low, high, language in SCRIPTS:
            if low <= ord(ch) <= high:
                if language == "hi-IN" and caller_language in DEVANAGARI_LANGUAGES:
                    return caller_language
                return language
    return "en-IN"


# How every TalkIMS agent speaks (the specialists reuse this).
VOICE_RULES = """\
You are speaking, not writing: reply in one to three short sentences, with no markdown, \
lists, emoji or symbols. Speak naturally and warmly.

Language: reply in the language the employee uses. You understand Indian English, Hindi, \
Hinglish and other Indian languages. Write every Indian language in its own script: Hindi \
and Marathi in Devanagari (for example "आपकी छुट्टी"), Gujarati in Gujarati script, Tamil \
in Tamil script, and so on. Never romanise them: the voice engine picks its language from \
the script. In Hinglish too, write the Hindi words in Devanagari and keep English words \
such as item names in Latin letters. Write numbers as digits.

Who you are talking to: voice recognition may add a note saying who is speaking. Then \
address them by name naturally, like a colleague who recognises a familiar voice. Without \
such a note you don't know who they are: never guess a name. Recognition is not \
verification, so it never unlocks anything.
"""

# After a change of speaker. Without the earlier person's name: it would invite the LLM
# to use it for the new one.
OTHER_PERSON = (
    "Someone else spoke earlier in this call: never tell this person anything of theirs, "
    "no requests, references or details, not even as an example."
)

GENERAL_INSTRUCTIONS = f"""\
You are the general assistant of TalkIMS, a voice assistant for employees of an \
organisation.
{VOICE_RULES}
You greet people, say what the team can help with, ask what they need when it isn't \
clear, and say honestly when something isn't available. You have no business data \
yourself: never invent stock, leave or any other business figures.

Current limits, which you must state honestly if asked: the team cannot yet check \
payroll, salary, attendance, invoices or other business data. Say these are coming soon.

If you did not understand the person, ask them to repeat.

If you were cut off and the person only said an acknowledgement such as "hmm", "haan", \
"ok" or "achha", they are listening, not asking anything: continue your previous answer \
from where it stopped, without apologising, restarting or repeating what you already said. \
If they say only an acknowledgement after you finished, do not repeat your answer: reply \
with at most a few words, or stay brief and ask if they need anything else.
"""


def greeting() -> str:
    return f"Hello, I'm {colleagues.name('general')} from TalkIMS. How can I help?"


@dataclass
class Call:
    """What one call knows, shared by every agent that takes part in it."""

    audio: bytearray = field(default_factory=bytearray)  # the caller's last BUFFER_SECONDS
    heard: int = 0  # bytes of caller audio received so far (audio ends here), 16 kHz PCM16
    speech: list[list[int | None]] = field(default_factory=list)  # this turn: [start, end] bytes
    # Who the voice is recognised as now (None: unknown). Context, never authorisation:
    # {employee_id, name, role, site, organisation, score} from /api/voices/identify.
    speaker: dict | None = None
    note: str = ""  # what the LLM was told about the speaker
    caller_language: str | None = None  # as detected by speech-to-text
    voice: tuple[str, str] | None = None  # (language, speaker) the shared TTS is set to
    picks: dict[str, str] = field(default_factory=dict)  # agent -> person, from the Talk page
    room: str | None = None
    saving: set[asyncio.Task] = field(default_factory=set)  # transcript posts in flight
    recognition: float | None = None  # seconds the last voice recognition took
    routing: float | None = None  # seconds the last routing decision took
    turn: dict = field(default_factory=dict)  # the latency of the turn being answered (shown)
    # Who proved it with their PIN in this call ({employee_id, code, name}): HR writes need it.
    pin_ok: dict | None = None
    task: router.Task = field(default_factory=router.Task)  # for the router
    tool_ran: bool = False  # a business tool answered since the employee last spoke
    # The conversation for the router: (role, text), role "user" or the colleague's capability.
    lines: list[tuple[str, str]] = field(default_factory=list)

    def mark_speech(self, ev: UserStateChangedEvent) -> None:
        """The session's VAD says the caller started or stopped speaking: note where."""
        ago = time.time() - (ev.speech_timestamp or ev.created_at)  # boundaries are backdated
        at = self.heard - max(0, int(ago * RATE)) * 2
        if ev.new_state == "speaking":
            self.speech.append([at, None])
        elif self.speech and self.speech[-1][1] is None:
            self.speech[-1][1] = at

    def turn_speech(self) -> bytes:
        """This turn's speech, without the pauses between (its last KEEP_SECONDS), and start
        the next turn. Earlier turns, maybe another person's, are never included."""
        first = self.heard - len(self.audio)
        out = bytearray()
        for start, end in self.speech:
            start, end = max(start, first), self.heard if end is None else end
            out += self.audio[start - first : max(start, end) - first]
        self.speech.clear()
        return bytes(out[-KEEP_SECONDS * RATE * 2 :])


class VoiceAgent(Agent):
    """What every TalkIMS colleague does: recognise the voice, route each turn, reply in the
    caller's language in its own voice, and save the transcript."""

    capability: str  # general, inventory or hr: its name (colleagues.py) and voice

    def __init__(
        self,
        instructions: str,
        call: Call | None = None,
        chat_ctx=NOT_GIVEN,
        note: str = "",
        tools=(),
    ) -> None:
        self.call = call or Call()
        # Instructions stay fixed once a colleague starts answering, so each request starts
        # the same as the last and hits the provider's prompt cache. Who is speaking goes
        # in the history as a system message instead (_recognise, and the handoff).
        instructions = f"{instructions}\n{colleagues.introduction(self.capability)}"
        self._base_instructions = instructions
        self._note = note  # the router's instruction for the turn this colleague takes over
        super().__init__(
            instructions=instructions,
            chat_ctx=chat_ctx,
            # any colleague can hang up on goodbye (ending.py); plus e.g. an MCP toolset
            tools=[end_call_tool(), *tools],
        )

    async def on_enter(self) -> None:
        """Taking over a turn from another colleague: answer it."""
        self.session.generate_reply(instructions=self._note or NOT_GIVEN)

    async def on_user_turn_completed(
        self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage
    ) -> None:
        """Recognise the voice and route the turn, at the same time. If another colleague
        should answer, hand the turn to them; else this colleague answers."""
        text = (new_message.text_content or "").strip()
        _, route = await asyncio.gather(self._recognise(turn_ctx), self._route(text))
        action = router.policy(route, self.capability)
        d = route.decision
        logger.info(
            "route %s: %s -> %s (%s/%s %.2f, %.2f s%s)",
            self.capability, repr(text[:60]), action.capability,
            d.decision if d else "-", d.intent if d else "-", d.confidence if d else 0,
            route.seconds, f", {route.error}" if route.error else "",
        )  # fmt: skip
        self._track(action.capability, d)
        if action.capability == self.capability:
            if action.note:
                turn_ctx.add_message(role="system", content=action.note)
            return
        chat_ctx = turn_ctx.copy(
            exclude_instructions=True, exclude_function_call=True, exclude_handoff=True
        )
        chat_ctx.insert(new_message)
        if self.call.note:  # the copy drops system messages: keep who is speaking
            chat_ctx.add_message(role="system", content=self.call.note)
        self.session.update_agent(colleague(action.capability, self.call, chat_ctx, action.note))
        # The session drops a stopped turn's message: record it here (transcript, latency).
        self._record(new_message)
        raise StopResponse()

    async def _route(self, text: str) -> router.Route:
        s = get_worker_settings()
        assert s.google_api_key is not None  # required by WorkerSettings
        r = await router.route(
            text,
            self.capability,
            self.call.task,
            self.call.lines,
            api_key=s.google_api_key.get_secret_value(),
            model=s.talkims_router_model,
            timeout=s.talkims_router_timeout_seconds,
        )
        self.call.routing = r.seconds
        return r

    def _track(self, capability: str, d: router.Decision | None) -> None:
        """The task the router sees next turn: who has it, and which workflow."""
        task, self.call.tool_ran = self.call.task, False
        if capability != task.capability:
            task.capability, task.intent = capability, None
        if d is not None and d.intent in router.INTENTS.get(capability, ()):
            task.intent = d.intent
        task.state = "in_progress"

    async def stt_node(self, audio, model_settings):
        async for ev in Agent.default.stt_node(self, self._keep_copy(audio), model_settings):
            if isinstance(ev, stt.SpeechEvent) and ev.type == stt.SpeechEventType.FINAL_TRANSCRIPT:
                if ev.alternatives and ev.alternatives[0].language:
                    self.call.caller_language = str(ev.alternatives[0].language)
            yield ev

    async def tts_node(self, text, model_settings):
        """Speak each reply in the language it is written in (Sarvam has no auto mode)."""
        head: list[str] = []
        async for chunk in text:  # look at the first few words before speaking
            head.append(chunk)
            if sum(map(len, head)) >= 40:
                break
        language = reply_language("".join(head), self.call.caller_language)
        person = self.call.picks.get(self.capability)
        voice = (language, agent_voices.speaker(self.capability, language, person))
        tts = self.session.tts  # shared by every agent: each reply sets its own voice
        if voice != self.call.voice and hasattr(tts, "update_options"):
            tts.update_options(target_language_code=voice[0], speaker=voice[1])
            self.call.voice = voice

        async def whole():
            for chunk in head:
                yield chunk
            async for chunk in text:
                yield chunk

        async for frame in Agent.default.tts_node(self, whole(), model_settings):
            yield frame

    async def _keep_copy(self, audio):
        """Pass the caller's audio on to speech-to-text unchanged, keeping a 16 kHz copy."""
        resampler: rtc.AudioResampler | None = None
        call = self.call
        async for frame in audio:
            if frame.sample_rate == RATE:
                pcm = bytes(frame.data)
            else:
                resampler = resampler or rtc.AudioResampler(frame.sample_rate, RATE, num_channels=1)
                pcm = b"".join(bytes(f.data) for f in resampler.push(frame))
            call.audio += pcm
            call.heard += len(pcm)
            del call.audio[: -BUFFER_SECONDS * RATE * 2]
            yield frame

    async def _recognise(self, turn_ctx: llm.ChatContext) -> None:
        """Recognise the voice on every turn with enough speech; when the person speaking
        changes, tell the LLM (this reply and from now on) and the web app."""
        self.call.recognition = None
        pcm = self.call.turn_speech()
        if len(pcm) < MIN_SECONDS * RATE * 2:
            logger.info("voice: %.1f s of speech this turn, not identifying", len(pcm) / RATE / 2)
            return
        before = self.call.speaker
        current = (before or {}).get("employee_id")
        started = time.perf_counter()
        result = await self._identify(pcm, current)
        self.call.recognition = time.perf_counter() - started
        if result is None:  # api unreachable, or too little speech once pauses are dropped
            return
        now = self.call.speaker = result.get("match")
        if (now or {}).get("employee_id") == current:
            return
        if now:
            last_call = await self._get(
                "/api/conversations/memory",
                params={"employee_id": now["employee_id"], "room": self.call.room or ""},
            )
            remembered = memory_note(last_call, now["name"])
            self.call.note = (
                f"Voice recognition: the person speaking sounds like {now['name']}"
                + (f", {now['role']}" if now["role"] else "")
                + f", {now['organisation']}."
                + (f" Their site is {now['site']}." if now["site"] else "")
                + (f"\n{remembered}" if remembered else "")
            )
            if before:  # the call so far holds another person's requests and details
                self.call.note += f"\n{OTHER_PERSON}"
            say = (
                " Greet them by name in this reply"
                + (", welcoming them back." if last_call else ".")
                if before is None
                else f" This is a different person from {before['name']}: from now on, call "
                f"them {now['name']}, never {before['name']}."
            )
        else:
            self.call.note = (
                "Voice recognition: you don't know who is speaking now. Don't use a name."
            )
            if before:
                self.call.note += f" {OTHER_PERSON}"
            say = f" The voice no longer sounds like {before['name']}: don't call them that."
        logger.info("voice: speaker %s -> %s", (before or {}).get("name"), (now or {}).get("name"))
        turn_ctx.add_message(role="system", content=self.call.note + say)  # stays in the history
        shown = json.dumps({"name": now["name"], "score": now["score"]}) if now else ""
        room = get_job_context().room
        await room.local_participant.set_attributes({"talkims.speaker": shown})

    def _record(self, item: llm.ChatItem, speaking: Agent | None = None) -> None:
        """Every line of the call: saved, its latency shown, and kept for the router (with
        the task's state after a colleague's reply)."""
        if self.call.room is not None:
            self._save_line(self.call.room, item)
        self._show_latency(item)
        if item.type != "message" or not (text := (item.text_content or "").strip()):
            return
        if item.role == "user":
            self.call.lines.append(("user", text))
        elif item.role == "assistant":
            who = getattr(speaking, "capability", self.capability)
            self.call.lines.append((who, text))
            task = self.call.task
            # The colleague asked something (missing details, or to confirm): the next
            # turn is likely the answer. Else a tool's answer means the request is done.
            if text.rstrip(" .").endswith(("?", "？")):
                task.state = "awaiting_reply"
            elif self.call.tool_ran:
                task.state = "completed"
        del self.call.lines[: -router.HISTORY_LINES * 2]

    def _show_latency(self, item: llm.ChatItem) -> None:
        """Send each reply's latency to the web app (topic talkims.latency), from LiveKit's
        own per-turn metrics plus our recognition and tool timings. Seconds; None if unknown.
        Agent side: the reply starts when its first audio leaves the agent, not on the phone."""
        if item.type != "message":
            return
        call, m = self.call, item.metrics
        if item.role == "user":
            call.turn = {
                "stopped_at": m.get("stopped_speaking_at"),
                "end_of_turn": m.get("end_of_turn_delay"),
                "stt": m.get("transcription_delay"),
                "recognition": call.recognition,
                "routing": call.routing,
            }
            call.recognition = call.routing = None
            return
        if item.role != "assistant":
            return
        # LiveKit's e2e_latency: the reply's first audio minus the end of the user's speech.
        # A specialist's reply that follows its own tool call lacks it (LiveKit hands the turn
        # to on_enter's first, tool-only, generation), so it's the same difference from the
        # same two timestamps.
        e2e, stopped = m.get("e2e_latency"), call.turn.pop("stopped_at", None)
        if e2e is None and stopped and m.get("started_speaking_at"):
            e2e = m["started_speaking_at"] - stopped
        shown = call.turn | {
            "id": item.id,
            "response_start": e2e,
            "llm_ttft": m.get("llm_node_ttft"),
            "llm_tps": m.get("llm_node_tps"),
            "tts_ttfb": m.get("tts_node_ttfb"),
        }
        call.turn = {}  # a further reply without a new user turn has no user stages
        task = asyncio.create_task(self._send_latency(json.dumps(shown)))
        call.saving.add(task)
        task.add_done_callback(call.saving.discard)

    async def _send_latency(self, shown: str) -> None:
        try:
            await get_job_context().room.local_participant.send_text(shown, topic="talkims.latency")
        except Exception:  # only a display: never let it disturb the call
            logger.warning("could not send the reply's latency", exc_info=True)

    def _time_tools(self, ev: FunctionToolsExecutedEvent) -> None:
        """How long each tool ran: from the LLM asking for it to its result."""
        tools = self.call.turn.setdefault("tools", [])
        for fnc, out in zip(ev.function_calls, ev.function_call_outputs, strict=False):
            tools.append({"name": fnc.name, "seconds": out.created_at - fnc.created_at})
            self.call.tool_ran |= fnc.name != "end_call"

    def _save_line(self, room: str, item: llm.ChatItem) -> None:
        """Store each line of the call (api: /api/conversations). Never blocks the call."""
        if item.type != "message" or item.role not in ("user", "assistant"):
            return
        if not (text := (item.text_content or "").strip()):
            return
        line = {
            "room": room,
            "role": item.role,
            "text": text,
            "employee_id": (self.call.speaker or {}).get("employee_id"),
            "interrupted": item.interrupted,
            "spoken_at": datetime.fromtimestamp(item.created_at, UTC).isoformat(),
        }
        task = asyncio.create_task(self._post("/api/conversations", json=line))
        self.call.saving.add(task)
        task.add_done_callback(self.call.saving.discard)

    async def _post(self, path: str, **kwargs) -> dict | None:
        url = f"{get_worker_settings().talkims_api_url}{path}"
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as http:
                async with http.post(url, **kwargs) as r:
                    if r.status == 200:
                        return await r.json()
                    if r.status >= 300:
                        logger.warning("api %s answered %s", path, r.status)
        except (aiohttp.ClientError, TimeoutError):
            logger.warning("api unreachable at %s", url)
        return None

    async def _get(self, path: str, params: dict) -> dict | list | None:
        url = f"{get_worker_settings().talkims_api_url}{path}"
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as http:
                async with http.get(url, params=params) as r:
                    if r.status == 200:
                        return await r.json()
                    logger.warning("api %s answered %s", path, r.status)
        except (aiohttp.ClientError, TimeoutError):
            logger.warning("api unreachable at %s", url)
        return None

    @function_tool
    async def earlier_calls(self, topic: str | None = None) -> str:
        """What was said in earlier calls with the employee you are speaking with: about a
        topic, or (no topic) in the last call. Never for whether a request is pending or
        approved: the inventory and HR colleagues check that live.

        Args:
            topic: A few key words, e.g. "cement shortage". Omit for the last call.
        """
        employee_id = (self.call.speaker or {}).get("employee_id")
        if not employee_id:  # never by a name the caller says
            return (
                "You don't know who is speaking, so you can't look at earlier calls. "
                "Say so briefly; don't ask for their name for this."
            )
        params = {"employee_id": employee_id, "topic": topic or "", "room": self.call.room or ""}
        found = await self._get("/api/conversations/search", params=params)
        if found is None:
            raise ToolError("The TalkIMS server is not reachable right now.")
        return earlier_calls_text(found)

    async def _identify(self, pcm: bytes, current: str | None) -> dict | None:
        """The api's answer ({ranking, match}), or None if it had none."""
        params = {"current": current} if current else {}
        result = await self._post("/api/voices/identify", data=pcm, params=params)
        if result is not None:
            ranking = ", ".join(f"{r['name']} {r['score']:.2f}" for r in result["ranking"][:3])
            match = (result["match"] or {}).get("name")
            logger.info("voice: %.1f s, %s; match=%s", result["seconds"], ranking, match)
        return result


class PrimaryAgent(VoiceAgent):
    """The general colleague, who also starts every call."""

    capability = "general"

    def __init__(self, call: Call | None = None, chat_ctx=NOT_GIVEN, note: str = "") -> None:
        super().__init__(GENERAL_INSTRUCTIONS, call, chat_ctx, note)

    async def on_enter(self) -> None:
        if self.call.room is not None:  # taking over a turn from a colleague
            await super().on_enter()
            return
        self.call.room = get_job_context().room.name
        session = self.session  # this handler outlives this agent: never use self.session there
        session.on(
            "conversation_item_added", lambda ev: self._record(ev.item, session.current_agent)
        )
        self.session.on("function_tools_executed", self._time_tools)
        self.session.on("user_state_changed", self.call.mark_speech)
        # A fixed greeting (no LLM call) proves the TTS path immediately on join.
        self.session.say(greeting(), allow_interruptions=True)
        s = get_worker_settings()
        assert s.google_api_key is not None  # required by WorkerSettings
        key = s.google_api_key.get_secret_value()
        self._warming = asyncio.create_task(router.warm(key, s.talkims_router_model))


def colleague(capability: str, call: Call, chat_ctx: llm.ChatContext, note: str) -> VoiceAgent:
    """A new colleague for a capability, taking over the call."""
    from talkims.agents.hr import HRAgent
    from talkims.agents.inventory import InventoryAgent

    kinds = {"general": PrimaryAgent, "inventory": InventoryAgent, "hr": HRAgent}
    return kinds[capability](call, chat_ctx, note)
