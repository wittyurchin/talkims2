"""Turn each test utterance into real speech-to-text output, the way a call would hear it.

Each `text` in test.jsonl is spoken by Sarvam TTS (bulbul:v4-flash, rotating through
voices that none of the colleagues use) and transcribed by Sarvam STT with the worker's
own settings (saaras:v4, hi-IN, codemix). Odia is also transcribed with od-IN, to show
what a regional deployment would hear. Results go to stt.jsonl; audio to .cache/.

    uv run python benchmarks/routing/speech.py      # from backend/, needs SARVAM_API_KEY
"""

from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path

import aiohttp

from talkims.platform.config import get_worker_settings

HERE = Path(__file__).parent
AUDIO = HERE.parents[1] / ".cache" / "routing-audio"
TTS = "https://api.sarvam.ai/text-to-speech"
STT = "https://api.sarvam.ai/speech-to-text"
VOICES = {
    "en": ["ishita_en_customer", "dev_en_conversational", "neha_en_customer",
           "rohan_en_recovery", "roopa_en_conversational"],
    "hi": ["amit_hi_conversational", "kavya_hi_conversational", "rahul_hi_conversational",
           "priya_hi_recovery", "mohit_hi_conversational"],
}  # fmt: skip
TTS_LANGUAGE = {"en": "en-IN", "hi": "hi-IN", "hinglish": "hi-IN", "od": "od-IN"}


async def speak(http, key: str, item: dict, n: int) -> bytes:
    voices = VOICES["en" if item["lang"] == "en" else "hi"]
    body = {
        "text": item["text"],
        "target_language_code": TTS_LANGUAGE[item["lang"]],
        "speaker": voices[n % len(voices)],
        "model": "bulbul:v4-flash",
        "speech_sample_rate": 16000,
    }
    async with http.post(TTS, json=body, headers={"api-subscription-key": key}) as r:
        answer = await r.json(content_type=None)
        if r.status != 200:
            raise RuntimeError(f"tts {r.status}: {answer}")
    return base64.b64decode(answer["audios"][0])


async def transcribe(http, key: str, wav: bytes, language: str, mode: str | None) -> str:
    form = aiohttp.FormData()
    form.add_field("file", wav, filename="audio.wav", content_type="audio/wav")
    form.add_field("model", "saaras:v4")
    form.add_field("language_code", language)
    if mode:
        form.add_field("mode", mode)
    async with http.post(STT, data=form, headers={"api-subscription-key": key}) as r:
        answer = await r.json(content_type=None)
        if r.status != 200:
            raise RuntimeError(f"stt {r.status}: {answer}")
    return answer.get("transcript", "")


async def main() -> None:
    s = get_worker_settings()
    assert s.sarvam_api_key is not None
    key = s.sarvam_api_key.get_secret_value()
    items = [json.loads(line) for line in (HERE / "test.jsonl").read_text().splitlines()]
    out = HERE / "stt.jsonl"
    done = (
        {json.loads(line)["id"] for line in out.read_text().splitlines()} if out.exists() else set()
    )
    AUDIO.mkdir(parents=True, exist_ok=True)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as http:
        with out.open("a") as f:
            for n, item in enumerate(items):
                if item["id"] in done:
                    continue
                wav = await speak(http, key, item, n)
                (AUDIO / f"{item['id']}.wav").write_bytes(wav)
                row = {
                    "id": item["id"],
                    "stt": await transcribe(
                        http, key, wav, s.talkims_stt_language, s.talkims_stt_mode
                    ),
                }
                if item["lang"] == "od":
                    row["stt_od"] = await transcribe(http, key, wav, "od-IN", None)
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
                f.flush()
                print(f"{n + 1}/{len(items)} {item['id']}: {row['stt'][:70]}")


if __name__ == "__main__":
    asyncio.run(main())
