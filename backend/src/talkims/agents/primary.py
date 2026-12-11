"""The primary TalkIMS voice agent: conversation, and greeting familiar voices by name.

Voice recognition is familiarity, not sign-in: a copy of the audio going to speech-to-text
is sent to the api's /api/voices/identify, and a confident match is told to the LLM.
Specialists (agents.inventory, agents.hr) are VoiceAgents too, sharing the call's state on handoff.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime

import aiohttp
from livekit import rtc
from livekit.agents import NOT_GIVEN, Agent, function_tool, get_job_context, llm, stt

from talkims.agents.ending import end_call_tool
from talkims.platform.config import get_worker_settings

logger = logging.getLogger("talkims.voice")
RATE = 16000
KEEP_SECONDS = 6  # of the caller's audio, for recognising their voice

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

PRIMARY_INSTRUCTIONS = f"""\
You are TalkIMS, a voice assistant for employees of an organisation.
{VOICE_RULES}
Inventory: for anything about stock, materials or material requests (checking stock, \
raising a request, the status of a request), call the inventory tool straight away, \
without saying anything first. The inventory specialist takes over and answers.

HR: for anything about the employee's leave (leave balance, applying for leave, the \
status of a leave request), call the hr tool straight away, without saying anything \
first. The HR specialist takes over and answers.

Current limits, which you must state honestly if asked:
- You cannot yet check payroll, attendance, invoices or other business data. Say these \
features are coming soon. Never invent business data.

If you did not understand the person, ask them to repeat.

If you were cut off and the person only said an acknowledgement such as "hmm", "haan", \
"ok" or "achha", they are listening, not asking anything: continue your previous answer \
from where it stopped, without apologising, restarting or repeating what you already said. \
If they say only an acknowledgement after you finished, do not repeat your answer: reply \
with at most a few words, or stay brief and ask if they need anything else.
"""

GREETING = "Hello, this is TalkIMS. How can I help?"


@dataclass
class Call:
    """What one call knows, shared by every agent that takes part in it."""

    audio: bytearray = field(default_factory=bytearray)  # last few seconds, 16 kHz PCM16
    speaker: dict | None = None  # who the voice was recognised as
    note: str = ""  # what the LLM was told about the speaker
    caller_language: str | None = None  # as detected by speech-to-text
    voice_language: str | None = None
    room: str | None = None
    saving: set[asyncio.Task] = field(default_factory=set)  # transcript posts in flight


class VoiceAgent(Agent):
    """What every TalkIMS agent does: recognise the voice, reply in the caller's language,
    and save the transcript."""

    def __init__(self, instructions: str, call: Call | None = None, chat_ctx=NOT_GIVEN) -> None:
        self.call = call or Call()
        self._base_instructions = instructions
        super().__init__(
            instructions=f"{instructions}\n{self.call.note}".strip(),
            chat_ctx=chat_ctx,
            tools=[end_call_tool()],  # any agent can hang up on goodbye (ending.py)
        )

    def handoff_context(self) -> llm.ChatContext:
        """The conversation so far, for the next agent (without our instructions and tools)."""
        return self.chat_ctx.copy(
            exclude_instructions=True, exclude_function_call=True, exclude_handoff=True
        )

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
        tts = self.session.tts
        if language != self.call.voice_language and hasattr(tts, "update_options"):
            tts.update_options(target_language_code=language)
            self.call.voice_language = language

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
        kept = self.call.audio
        async for frame in audio:
            if frame.sample_rate == RATE:
                kept += bytes(frame.data)
            else:
                resampler = resampler or rtc.AudioResampler(frame.sample_rate, RATE, num_channels=1)
                for f in resampler.push(frame):
                    kept += bytes(f.data)
            del kept[: -KEEP_SECONDS * RATE * 2]
            yield frame

    async def on_user_turn_completed(
        self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage
    ) -> None:
        if self.call.speaker is not None:
            return
        if len(self.call.audio) < RATE * 2:
            seconds = len(self.call.audio) / (RATE * 2)
            logger.info("voice: only %.1f s of audio kept, not identifying", seconds)
            return
        match = await self._identify(bytes(self.call.audio))
        if match is None:
            return
        self.call.speaker = match
        note = (
            f"Voice recognition: the person speaking sounds like {match['name']}"
            + (f", {match['role']}" if match["role"] else "")
            + (f" at {match['site']}" if match["site"] else "")
            + f", {match['organisation']}. Greet them by name in this reply."
        )
        turn_ctx.add_message(role="system", content=note)
        self.call.note = note.removesuffix(" Greet them by name in this reply.")
        await self.update_instructions(f"{self._base_instructions}\n{self.call.note}")
        room = get_job_context().room
        await room.local_participant.set_attributes(
            {"talkims.speaker": json.dumps({"name": match["name"], "score": match["score"]})}
        )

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

    async def _identify(self, pcm: bytes) -> dict | None:
        result = await self._post("/api/voices/identify", data=pcm) or {}
        top = (result.get("ranking") or [{}])[0]
        logger.info(
            "voice: best %s %.2f, match=%s",
            top.get("name"),
            top.get("score", 0),
            bool(result.get("match")),
        )
        return result.get("match")


class PrimaryAgent(VoiceAgent):
    def __init__(self, call: Call | None = None, chat_ctx=NOT_GIVEN) -> None:
        super().__init__(PRIMARY_INSTRUCTIONS, call, chat_ctx)

    async def on_enter(self) -> None:
        if self.call.room is not None:  # back from a specialist: answer what was asked
            self.session.generate_reply()
            return
        room = self.call.room = get_job_context().room.name
        self.session.on("conversation_item_added", lambda ev: self._save_line(room, ev.item))
        # A fixed greeting (no LLM call) proves the TTS path immediately on join.
        self.session.say(GREETING, allow_interruptions=True)

    @function_tool
    async def inventory(self) -> Agent:
        """Bring in the inventory specialist: for stock of any material at any site,
        raising a material request, or the status of a material request."""
        from talkims.agents.inventory import InventoryAgent

        logger.info("handoff: primary -> inventory")
        return InventoryAgent(self.call, self.handoff_context())

    @function_tool
    async def hr(self) -> Agent:
        """Bring in the HR specialist: for the employee's leave balance, applying for
        leave, or the status of a leave request."""
        from talkims.agents.hr import HRAgent

        logger.info("handoff: primary -> hr")
        return HRAgent(self.call, self.handoff_context())
