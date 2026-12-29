import pytest
from pydantic import ValidationError

from talkims.platform.config import ApiSettings, WorkerSettings


def test_livekit_url_must_be_websocket(monkeypatch):
    monkeypatch.setenv("LIVEKIT_URL", "https://example.livekit.cloud")
    with pytest.raises(ValidationError, match="wss://"):
        ApiSettings()


def test_api_settings_do_not_require_provider_keys():
    s = ApiSettings()
    assert s.talkims_agent_name == "talkims-agent-test"


def test_worker_requires_keys_for_selected_providers(monkeypatch):
    with pytest.raises(ValidationError) as e:
        WorkerSettings()
    assert "SARVAM_API_KEY" in str(e.value) and "GOOGLE_API_KEY" not in str(e.value)
    monkeypatch.setenv("TALKIMS_LLM_PROVIDER", "google")
    with pytest.raises(ValidationError, match="GOOGLE_API_KEY"):
        WorkerSettings()


def test_setup_page_model_replaces_the_llm_and_router(monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", "s")
    s = WorkerSettings()  # no Google key: Sarvam does everything
    assert (s.talkims_llm_provider, s.talkims_llm_model) == ("sarvam", "gemma4")
    s.use_model("sarvam-105b")
    assert s.talkims_llm_model == "sarvam-105b"
    assert s.router() == {"model": "gemma4", "api_key": "s"}
    for bad in ("gemini-4-hydrogen", "gpt-1"):  # no key for it, or not on the list
        with pytest.raises(ValueError):
            s.use_model(bad)
    assert s.talkims_llm_model == "sarvam-105b"  # refused: the call keeps what it had
    monkeypatch.setenv("GOOGLE_API_KEY", "g")
    s = WorkerSettings()
    s.use_model("gemini-4-hydrogen")
    assert s.router() == {"model": "gemini-3.5-flash-lite", "api_key": "g"}


def test_worker_anthropic_provider_needs_anthropic_key(monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", "x")
    monkeypatch.setenv("TALKIMS_LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("TALKIMS_LLM_MODEL", "claude-opus-5-5")
    with pytest.raises(ValidationError, match="ANTHROPIC_API_KEY"):
        WorkerSettings()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "y")
    assert WorkerSettings().talkims_llm_model == "claude-opus-5-5"


def test_worker_defaults_use_current_sarvam_models(monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", "x")
    monkeypatch.setenv("GOOGLE_API_KEY", "y")
    s = WorkerSettings()
    assert s.talkims_stt_model == "saaras:v4"
    assert s.talkims_tts_model == "bulbul:v4-flash"


def test_worker_builds_sarvam_plugins_with_current_models(monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", "x")
    monkeypatch.setenv("GOOGLE_API_KEY", "y")
    from talkims.agents.providers import build_stt, build_tts

    s = WorkerSettings()
    stt = build_stt(s)
    tts = build_tts(s)
    assert stt.model == "saaras:v4"
    assert tts.model == "bulbul:v4-flash"


def test_blank_optional_values_are_treated_as_unset(monkeypatch):
    monkeypatch.setenv("TALKIMS_ACCESS_CODE", "")
    monkeypatch.setenv("TALKIMS_ROOM_TOKEN_TTL_SECONDS", "")
    s = ApiSettings()
    assert s.talkims_access_code is None
    assert s.talkims_room_token_ttl_seconds == 120


def test_blank_required_secret_is_rejected(monkeypatch):
    monkeypatch.setenv("LIVEKIT_API_SECRET", "")
    with pytest.raises(ValidationError):
        ApiSettings()


def test_barge_in_defaults_are_faster_than_sdk(monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", "x")
    monkeypatch.setenv("GOOGLE_API_KEY", "y")
    s = WorkerSettings()
    assert s.talkims_interrupt_min_speech_seconds == 0.3
    assert s.talkims_aec_warmup_seconds == 1.0
    monkeypatch.setenv("TALKIMS_INTERRUPT_MIN_SPEECH_SECONDS", "0.05")
    with pytest.raises(ValidationError):
        WorkerSettings()
