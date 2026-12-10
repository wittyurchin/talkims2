"""Identity policy settings: PIN hashing, lockout, session lifetimes, service auth."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field, SecretStr, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from talkims.platform import config


class IdentitySettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=config._ENV_FILES, extra="ignore")

    @field_validator("*", mode="before")
    @classmethod
    def _blank_is_unset(cls, v: object, info: ValidationInfo) -> object:
        if isinstance(v, str) and not v.strip():
            return cls.model_fields[info.field_name].get_default(call_default_factory=True)
        return v

    # --- PIN hashing (Argon2id). Defaults follow RFC 9106's second recommended option.
    talkims_pin_argon2_time_cost: int = Field(default=3, ge=1)
    talkims_pin_argon2_memory_kib: int = Field(default=65536, ge=8192)
    talkims_pin_argon2_parallelism: int = Field(default=4, ge=1)
    # Server-side secret mixed into every PIN (HMAC-SHA256) before Argon2id. A 6-digit PIN
    # has only 10^6 values, so without a pepper a stolen hash table can be brute-forced
    # offline. Keep it outside the database (env/KMS). Rotating it requires PIN resets.
    talkims_pin_pepper: SecretStr | None = None

    # --- Lockout (persisted in PostgreSQL, survives restarts).
    talkims_pin_max_attempts: int = Field(default=5, ge=1, le=20)
    talkims_pin_lockout_seconds: int = Field(default=900, ge=30)
    talkims_device_max_failed_attempts: int = Field(default=10, ge=1, le=100)
    talkims_device_lockout_seconds: int = Field(default=900, ge=30)

    # --- Sessions. Shared devices: short idle and absolute limits (blueprint section 3).
    talkims_access_token_ttl_seconds: int = Field(default=300, ge=30, le=3600)
    talkims_shared_idle_timeout_seconds: int = Field(default=180, ge=30)
    talkims_shared_absolute_timeout_seconds: int = Field(default=1800, ge=60)
    talkims_personal_idle_timeout_seconds: int = Field(default=1800, ge=60)
    talkims_personal_absolute_timeout_seconds: int = Field(default=43200, ge=300)

    # --- One-time codes.
    talkims_pin_setup_code_ttl_seconds: int = Field(default=86400, ge=300)
    talkims_device_code_ttl_seconds: int = Field(default=3600, ge=60)

    # --- Worker contract (see docs/architecture/identity-session-contract.md).
    talkims_session_reference_ttl_seconds: int = Field(default=60, ge=10, le=600)
    # Shared secret the LiveKit worker presents on /internal/identity/*. Unset → the
    # internal endpoints answer 503, so nothing can exchange session references.
    talkims_worker_service_token: SecretStr | None = None

    # --- Browser cookies (device credential and refresh token are HttpOnly cookies).
    # Leave true; browsers treat http://localhost as secure for this purpose.
    talkims_cookie_secure: bool = True

    @field_validator("talkims_worker_service_token")
    @classmethod
    def _service_token_strength(cls, v: SecretStr | None) -> SecretStr | None:
        if v is not None and len(v.get_secret_value()) < 32:
            raise ValueError("TALKIMS_WORKER_SERVICE_TOKEN must be at least 32 characters")
        return v


@lru_cache
def get_identity_settings() -> IdentitySettings:
    return IdentitySettings()
