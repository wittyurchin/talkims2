"""Speech and reasoning providers, built from configuration (and the Setup page's model).

Providers are LiveKit plugin instances, so swapping them never touches agent code.
Model IDs are always passed explicitly: the LiveKit plugin defaults lag the vendors'
current models (e.g. Sarvam realtime STT defaults to saaras:v3-realtime).
"""

from __future__ import annotations

import uuid

from livekit.agents import llm, stt, tts
from livekit.plugins import anthropic, google, sarvam

from talkims.platform.config import WorkerSettings

GEMINI_THINKING_LEVEL = "low"  # thinking delays the first spoken word


def build_stt(settings: WorkerSettings) -> stt.STT:
    if settings.talkims_speech_provider == "sarvam":
        assert settings.sarvam_api_key is not None
        # Realtime WebSocket STT with server-side VAD endpointing (Sarvam's recommended
        # LiveKit setup is to let STT end the turn).
        return sarvam.STTRealtime(
            model=settings.talkims_stt_model,
            language=settings.talkims_stt_language,
            mode=settings.talkims_stt_mode,
            endpointing="vad",
            sample_rate=16000,
            api_key=settings.sarvam_api_key.get_secret_value(),
        )
    raise ValueError(f"unsupported speech provider: {settings.talkims_speech_provider}")


def build_tts(settings: WorkerSettings) -> tts.TTS:
    if settings.talkims_speech_provider == "sarvam":
        assert settings.sarvam_api_key is not None
        return sarvam.TTS(
            model=settings.talkims_tts_model,
            target_language_code=settings.talkims_tts_language,
            speech_sample_rate=24000,
            api_key=settings.sarvam_api_key.get_secret_value(),
        )
    raise ValueError(f"unsupported speech provider: {settings.talkims_speech_provider}")


def build_llm(settings: WorkerSettings) -> llm.LLM:
    if settings.talkims_llm_provider == "google":
        assert settings.google_api_key is not None
        return google.LLM(
            model=settings.talkims_llm_model,
            api_key=settings.google_api_key.get_secret_value(),
            # Gemini 4's server default thinks like "high" (~9 s on a small question);
            # "low" answers in about half the time. gemini-4-hydrogen rejects "minimal".
            thinking_config={"thinking_level": GEMINI_THINKING_LEVEL},
        )
    if settings.talkims_llm_provider == "anthropic":
        assert settings.anthropic_api_key is not None
        return anthropic.LLM(
            model=settings.talkims_llm_model,
            api_key=settings.anthropic_api_key.get_secret_value(),
        )
    if settings.talkims_llm_provider == "sarvam":
        assert settings.sarvam_api_key is not None
        return sarvam.LLM(
            model=settings.talkims_llm_model,
            api_key=settings.sarvam_api_key.get_secret_value(),
            # One id per call (build_llm runs once per session): Sarvam routes the call's
            # requests together, so each reuses the cached prefix of the last.
            extra_headers={"x-session-affinity": str(uuid.uuid4())},
        )
    raise ValueError(f"unsupported LLM provider: {settings.talkims_llm_provider}")


def describe(settings: WorkerSettings) -> str:
    """Non-secret one-line summary for logs."""
    return (
        f"stt={settings.talkims_speech_provider}:{settings.talkims_stt_model}"
        f"({settings.talkims_stt_language},{settings.talkims_stt_mode}) "
        f"tts={settings.talkims_speech_provider}:{settings.talkims_tts_model}"
        f"({settings.talkims_tts_language}) "
        f"llm={settings.talkims_llm_provider}:{settings.talkims_llm_model}"
        + (
            f"(thinking {GEMINI_THINKING_LEVEL})"
            if settings.talkims_llm_provider == "google"
            else ""
        )
    )
