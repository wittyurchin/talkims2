"""The primary TalkIMS voice agent: conversation, and greeting familiar voices by name.

Voice recognition is familiarity, not sign-in: a copy of the audio going to speech-to-text
is sent to the api's /api/voices/identify, and a confident match is told to the LLM.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime

import aiohttp
from livekit import rtc
from livekit.agents import Agent, get_job_context, llm

from talkims.platform.config import get_worker_settings

logger = logging.getLogger("talkims.voice")
RATE = 16000
KEEP_SECONDS = 6  # of the caller's audio, for recognising their voice

PRIMARY_INSTRUCTIONS = """\
You are TalkIMS, a voice assistant for employees of an organisation. You are speaking, \
not writing: reply in one to three short sentences, with no markdown, lists, emoji or \
symbols. Speak naturally and warmly.

Language: reply in the language the employee uses. You understand Indian English, Hindi \
and Hinglish. When you use Hindi words, write them in Devanagari script (for example \
"आपकी छुट्टी"), never in romanised Hindi, because the voice engine pronounces Devanagari \
correctly. Write numbers as digits.

Who you are talking to: voice recognition may add a note saying who is speaking. Then \
address them by name naturally, like a colleague who recognises a familiar voice. Without \
such a note you don't know who they are: never guess a name. Recognition is not \
verification, so it never unlocks anything.

Current limits, which you must state honestly if asked:
- You cannot yet check stock, leave, invoices or any business data, and you cannot \
perform actions. Say these features are coming soon. Never invent business data.

If you did not understand the person, ask them to repeat.

If you were cut off and the person only said an acknowledgement such as "hmm", "haan", \
"ok" or "achha", they are listening, not asking anything: continue your previous answer \
from where it stopped, without apologising, restarting or repeating what you already said. \
If they say only an acknowledgement after you finished, do not repeat your answer: reply \
with at most a few words, or stay brief and ask if they need anything else.
"""

GREETING = "Hello, this is TalkIMS. How can I help?"


class PrimaryAgent(Agent):
    def __init__(self) -> None:
        super().__init__(instructions=PRIMARY_INSTRUCTIONS)
        self._audio = bytearray()  # the caller's last few seconds, 16 kHz PCM16
        self._speaker: dict | None = None
        self._saving: set[asyncio.Task] = set()  # transcript posts in flight

    async def on_enter(self) -> None:
        room = get_job_context().room.name
        self.session.on("conversation_item_added", lambda ev: self._save_line(room, ev.item))
        # A fixed greeting (no LLM call) proves the TTS path immediately on join.
        self.session.say(GREETING, allow_interruptions=True)

    def stt_node(self, audio, model_settings):
        return Agent.default.stt_node(self, self._keep_copy(audio), model_settings)

    async def _keep_copy(self, audio):
        """Pass the caller's audio on to speech-to-text unchanged, keeping a 16 kHz copy."""
        resampler: rtc.AudioResampler | None = None
        async for frame in audio:
            if frame.sample_rate == RATE:
                self._audio += bytes(frame.data)
            else:
                resampler = resampler or rtc.AudioResampler(frame.sample_rate, RATE, num_channels=1)
                for f in resampler.push(frame):
                    self._audio += bytes(f.data)
            del self._audio[: -KEEP_SECONDS * RATE * 2]
            yield frame

    async def on_user_turn_completed(
        self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage
    ) -> None:
        if self._speaker is not None:
            return
        if len(self._audio) < RATE * 2:
            seconds = len(self._audio) / (RATE * 2)
            logger.info("voice: only %.1f s of audio kept, not identifying", seconds)
            return
        match = await self._identify(bytes(self._audio))
        if match is None:
            return
        self._speaker = match
        note = (
            f"Voice recognition: the person speaking sounds like {match['name']}"
            + (f", {match['role']}" if match["role"] else "")
            + (f" at {match['site']}" if match["site"] else "")
            + f", {match['organisation']}. Greet them by name in this reply."
        )
        turn_ctx.add_message(role="system", content=note)
        await self.update_instructions(f"{PRIMARY_INSTRUCTIONS}\n{note}")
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
            "employee_id": (self._speaker or {}).get("employee_id"),
            "interrupted": item.interrupted,
            "spoken_at": datetime.fromtimestamp(item.created_at, UTC).isoformat(),
        }
        task = asyncio.create_task(self._post("/api/conversations", json=line))
        self._saving.add(task)
        task.add_done_callback(self._saving.discard)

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
