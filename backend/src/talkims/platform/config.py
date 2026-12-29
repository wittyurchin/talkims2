"""Server-side configuration, loaded from environment variables (or a .env file).

Secrets in this module are server-only. Nothing here may be returned to the browser.
The API process and the agent worker process each load only the settings they need,
so a misconfigured provider key cannot stop the API from starting, and vice versa.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from talkims import llm_models

_ENV_FILES = (".env", "../.env")


class LiveKitSettings(BaseSettings):
    """LiveKit Cloud project credentials. Shared by the API and the worker."""

    model_config = SettingsConfigDict(env_file=_ENV_FILES, extra="ignore")

    @field_validator("*", mode="before")
    @classmethod
    def _blank_is_unset(cls, v: object, info: ValidationInfo) -> object:
        # `KEY=` in .env means "not set" for optional values, not an empty secret.
        if isinstance(v, str) and not v.strip():
            field = cls.model_fields[info.field_name]
            if not field.is_required():
                return field.get_default(call_default_factory=True)
            raise ValueError(f"{info.field_name.upper()} must not be blank")
        return v

    livekit_url: str = Field(
        description="LiveKit Cloud project URL, e.g. wss://<project>.livekit.cloud"
    )
    livekit_api_key: SecretStr
    livekit_api_secret: SecretStr
    talkims_agent_name: str = Field(
        default="talkims-agent",
        description="Name the worker registers under. Explicit dispatch only targets this name.",
    )

    @field_validator("livekit_url")
    @classmethod
    def _url_must_be_websocket(cls, v: str) -> str:
        v = v.strip()
        if not v.startswith(("wss://", "ws://")):
            raise ValueError("LIVEKIT_URL must start with wss:// (or ws:// for local testing)")
        return v

    @field_validator("talkims_agent_name")
    @classmethod
    def _agent_name_not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("TALKIMS_AGENT_NAME must not be blank")
        return v.strip()


class ApiSettings(LiveKitSettings):
    """Settings for the FastAPI process."""

    # Room tokens only need to live long enough to join; the session continues after expiry.
    talkims_room_token_ttl_seconds: int = Field(default=120, ge=30, le=600)
    talkims_cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "https://localhost:5173"]
    )
    # Optional shared code that protects the anonymous P1 token endpoint (it spends
    # LiveKit/STT/LLM credit). Strongly recommended when exposing the dev server on a LAN.
    talkims_access_code: SecretStr | None = None
    talkims_log_level: str = "INFO"


class ColleagueSettings(BaseSettings):
    """The AI colleagues' names, if not the defaults (talkims.colleagues). Both processes."""

    model_config = SettingsConfigDict(env_file=_ENV_FILES, extra="ignore")

    # JSON per capability, e.g. {"hr": {"name": "Priya"}}. Empty: Maya, Ravi, Shruti.
    talkims_colleagues: dict[str, dict[str, str]] = Field(default_factory=dict)

    @field_validator("talkims_colleagues", mode="before")
    @classmethod
    def _blank_is_default(cls, v: object) -> object:
        return {} if isinstance(v, str) and not v.strip() else v


ReasoningProvider = Literal["google", "anthropic", "sarvam"]
SpeechProvider = Literal["sarvam"]


class WorkerSettings(LiveKitSettings):
    """Settings for the LiveKit Agents worker process."""

    # Speech (P1 candidate: Sarvam). Current models are set explicitly because the
    # LiveKit plugin defaults (saaras:v3-realtime, bulbul:v3) are older generations.
    talkims_speech_provider: SpeechProvider = "sarvam"
    sarvam_api_key: SecretStr | None = None
    talkims_stt_model: str = "saaras:v4"
    # hi-IN with codemix mode transcribes Hindi in Devanagari and English words in Latin, so
    # English, Hindi and Hinglish all work without switching. ("auto" detection mislabels
    # short Hindi as English.) For a regional language, set its code (gu-IN, ta-IN, …).
    talkims_stt_language: str = "hi-IN"
    talkims_stt_mode: str = "codemix"
    talkims_tts_model: str = "bulbul:v4-flash"
    # Voice language for the greeting; after that each reply switches automatically to the
    # language it is written in (talkims.agents.primary.reply_language).
    talkims_tts_language: str = "en-IN"

    # LiveKit Cloud observability: session audio, transcript, traces (STT/LLM/TTS spans
    # incl. LLM input/output) and logs. On for development; set false for real users.
    talkims_session_recording: bool = True

    # Reasoning LLM, behind the LiveKit LLM plugin interface. The Setup page's choice
    # replaces both at the start of each call (use_model); these are for tests and for
    # when the api can't be reached.
    talkims_llm_provider: ReasoningProvider = "sarvam"
    talkims_llm_model: str = llm_models.DEFAULT
    google_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    # The router (talkims.router): a small model that decides, every turn, which colleague
    # answers. Unset: the reasoning provider's (llm_models.ROUTERS).
    talkims_router_model: str | None = None
    talkims_router_timeout_seconds: float = Field(default=1.5, ge=0.3, le=5.0)

    # Barge-in tuning. Seconds of user speech before the agent stops talking
    # (SDK default 0.5), and seconds at the start of the first agent reply during
    # which interruptions are ignored while echo cancellation settles (SDK default 3.0).
    talkims_interrupt_mode: Literal["vad", "adaptive"] = "adaptive"
    talkims_interrupt_min_speech_seconds: float = Field(default=0.3, ge=0.1, le=2.0)
    talkims_interrupt_min_words: int = Field(default=0, ge=0, le=5)
    talkims_false_interruption_timeout_seconds: float = Field(default=2.0, ge=0.5, le=5.0)
    talkims_aec_warmup_seconds: float = Field(default=1.0, ge=0.0, le=3.0)
    # Publish per-interruption timings (T0–T4) to the room for measurement clients.
    talkims_bargein_diagnostics: bool = False

    talkims_log_level: str = "INFO"

    # The api, for voice recognition (/api/voices/identify). The worker never sees the DB.
    talkims_api_url: str = "http://localhost:8000"

    @model_validator(mode="after")
    def _provider_credentials_present(self) -> WorkerSettings:
        missing: list[str] = []
        if self.talkims_speech_provider == "sarvam" and not self.sarvam_api_key:
            missing.append("SARVAM_API_KEY (required by TALKIMS_SPEECH_PROVIDER=sarvam)")
        if self.talkims_llm_provider == "google" and not self.google_api_key:
            missing.append("GOOGLE_API_KEY (required by TALKIMS_LLM_PROVIDER=google)")
        if self.talkims_llm_provider == "sarvam" and not self.sarvam_api_key:
            missing.append("SARVAM_API_KEY (required by TALKIMS_LLM_PROVIDER=sarvam)")
        if self.talkims_llm_provider == "anthropic" and not self.anthropic_api_key:
            missing.append("ANTHROPIC_API_KEY (required by TALKIMS_LLM_PROVIDER=anthropic)")
        if missing:
            raise ValueError("missing provider credentials: " + "; ".join(missing))
        return self

    def use_model(self, model: str) -> None:
        """Answer this call with a model from the Setup page. Raises ValueError if it isn't
        a known one or its key is missing."""
        if model not in llm_models.MODELS:
            raise ValueError(f"unknown model {model!r}")
        provider = llm_models.MODELS[model]["provider"]
        if not getattr(self, f"{provider}_api_key"):
            raise ValueError(f"{model} needs {provider.upper()}_API_KEY")
        self.talkims_llm_provider, self.talkims_llm_model = provider, model

    def router(self) -> dict[str, str]:
        """The router's model and its provider's key (router.route's arguments)."""
        model = self.talkims_router_model or llm_models.ROUTERS[self.talkims_llm_provider]
        key = self.google_api_key if model.startswith("gemini") else self.sarvam_api_key
        return {"model": model, "api_key": key.get_secret_value() if key else ""}


class InvenTreeSettings(BaseSettings):
    """The InvenTree inventory system (deploy/inventree): one demo service account."""

    model_config = SettingsConfigDict(env_file=_ENV_FILES, extra="ignore")

    inventree_url: str = "http://localhost:8090"
    inventree_user: str = "talkims"
    inventree_password: SecretStr = SecretStr("talkims-demo")
    inventree_site_url: str = "http://localhost:8090"  # in the browser (Setup page)


@lru_cache
def get_inventree_settings() -> InvenTreeSettings:
    return InvenTreeSettings()


class HorillaSettings(BaseSettings):
    """Horilla HR and horilla-mcp (deploy/horilla). Employees log in with their code and
    the one demo password; the MCP server (and the accounts service) want the bearer token."""

    model_config = SettingsConfigDict(env_file=_ENV_FILES, extra="ignore")

    horilla_url: str = "http://localhost:8092"
    horilla_password: SecretStr = SecretStr("talkims-demo")
    horilla_mcp_url: str = "http://localhost:9001/mcp"
    horilla_mcp_token: SecretStr = SecretStr("talkims-demo-mcp-token-0123456789")
    horilla_accounts_url: str = "http://localhost:9002"  # deploy/horilla/accounts.py
    horilla_site_url: str = "http://localhost:8092"  # in the browser (Setup page)


@lru_cache
def get_horilla_settings() -> HorillaSettings:
    return HorillaSettings()


class ManualsSettings(BaseSettings):
    """The plant's troubleshooting documents (talkims.manuals): a Gemini File Search store.
    Both processes: the api uploads documents, the worker's LLM searches them."""

    model_config = SettingsConfigDict(env_file=_ENV_FILES, extra="ignore")

    google_api_key: SecretStr
    talkims_manuals_store: str = "talkims-manuals"  # the store's display name


@lru_cache
def get_manuals_settings() -> ManualsSettings:
    return ManualsSettings()  # type: ignore[call-arg]


@lru_cache
def get_api_settings() -> ApiSettings:
    return ApiSettings()  # type: ignore[call-arg]


@lru_cache
def get_worker_settings() -> WorkerSettings:
    return WorkerSettings()  # type: ignore[call-arg]


@lru_cache
def get_colleague_settings() -> ColleagueSettings:
    return ColleagueSettings()
