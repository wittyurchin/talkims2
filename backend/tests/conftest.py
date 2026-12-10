import os

import pytest

# Test-only, fake credentials. Set before talkims.main is imported (it builds the app at
# import time). These never reach LiveKit: tests only sign and decode tokens locally.
TEST_ENV = {
    "LIVEKIT_URL": "wss://talkims-test.livekit.cloud",
    "LIVEKIT_API_KEY": "APItestkey",
    "LIVEKIT_API_SECRET": "test-secret-that-is-long-enough-for-hs256-signing-0123456789",
    "TALKIMS_AGENT_NAME": "talkims-agent-test",
}
os.environ.update(TEST_ENV)


@pytest.fixture(autouse=True)
def _fresh_settings(monkeypatch):
    """Isolate tests from any developer .env file and reset cached settings."""
    from talkims.platform import config

    for key in ("TALKIMS_ACCESS_CODE", "SARVAM_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(config, "_ENV_FILES", ())
    for cls in (config.LiveKitSettings, config.ApiSettings, config.WorkerSettings):
        monkeypatch.setitem(cls.model_config, "env_file", None)
    config.get_api_settings.cache_clear()
    config.get_worker_settings.cache_clear()
    yield
    config.get_api_settings.cache_clear()
    config.get_worker_settings.cache_clear()
