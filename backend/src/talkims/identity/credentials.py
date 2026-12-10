"""Credential primitives: PIN policy and hashing, opaque tokens, one-time codes.

Plaintext PINs exist only as function arguments here. They are never logged, stored,
returned or included in exceptions.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from argon2.low_level import Type

from talkims.identity.settings import IdentitySettings

PIN_LENGTH = 6


class WeakPinError(ValueError):
    """The PIN does not meet the policy. The message never contains the PIN."""


def validate_pin_policy(pin: str) -> None:
    if len(pin) != PIN_LENGTH or not pin.isascii() or not pin.isdigit():
        raise WeakPinError(f"PIN must be exactly {PIN_LENGTH} digits.")
    if len(set(pin)) == 1:
        raise WeakPinError("PIN must not repeat a single digit.")
    steps = {(int(b) - int(a)) % 10 for a, b in zip(pin, pin[1:], strict=False)}
    if steps in ({1}, {9}):
        raise WeakPinError("PIN must not be a run of consecutive digits.")


def is_well_formed_pin(pin: str) -> bool:
    return len(pin) == PIN_LENGTH and pin.isascii() and pin.isdigit()


@dataclass(frozen=True)
class PinHash:
    encoded: str
    peppered: bool


class PinHasher:
    """Argon2id with an optional server-side pepper (HMAC-SHA256 before hashing)."""

    def __init__(self, settings: IdentitySettings) -> None:
        self._ph = PasswordHasher(
            time_cost=settings.talkims_pin_argon2_time_cost,
            memory_cost=settings.talkims_pin_argon2_memory_kib,
            parallelism=settings.talkims_pin_argon2_parallelism,
            hash_len=32,
            salt_len=16,
            type=Type.ID,
        )
        pepper = settings.talkims_pin_pepper
        self._pepper = pepper.get_secret_value().encode() if pepper else None
        # Verified against when the employee has no credential, so response time does
        # not reveal whether a PIN exists.
        self._dummy = self._ph.hash(secrets.token_hex(8))

    @property
    def pepper_enabled(self) -> bool:
        return self._pepper is not None

    def _material(self, pin: str, peppered: bool) -> str:
        if not peppered:
            return pin
        if self._pepper is None:
            raise RuntimeError("PIN hash is peppered but TALKIMS_PIN_PEPPER is not configured")
        return hmac.new(self._pepper, pin.encode(), hashlib.sha256).hexdigest()

    def hash(self, pin: str) -> PinHash:
        validate_pin_policy(pin)
        peppered = self.pepper_enabled
        return PinHash(self._ph.hash(self._material(pin, peppered)), peppered)

    def verify(self, stored: PinHash, pin: str) -> bool:
        try:
            return self._ph.verify(stored.encoded, self._material(pin, stored.peppered))
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    def verify_dummy(self, pin: str) -> None:
        try:
            self._ph.verify(self._dummy, pin)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            pass

    def needs_rehash(self, stored: PinHash) -> bool:
        return self._ph.check_needs_rehash(stored.encoded) or stored.peppered != self.pepper_enabled


# --- Opaque bearer tokens -------------------------------------------------------------
# High-entropy random values (256 bits). Only their SHA-256 digest is stored, so a
# database read does not yield usable tokens. A slow hash is unnecessary at this entropy.

TOKEN_PREFIXES = {
    "access": "tka_",
    "refresh": "tkr_",
    "device": "tkd_",
    "session_reference": "tks_",
    "worker_credential": "tkw_",
}


def new_token(kind: str) -> str:
    return TOKEN_PREFIXES[kind] + secrets.token_urlsafe(32)


def token_digest(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


# --- One-time human-typed codes (PIN setup, device registration) -----------------------
# 10 characters from a 32-symbol alphabet without look-alikes (no I, O, 0, 1) = 50 bits.
# Stored as a digest; failed attempts count towards the same persisted lockouts as PINs.

_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def new_one_time_code() -> str:
    raw = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(10))
    return f"{raw[:5]}-{raw[5:]}"


def normalise_code(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isalnum())


def code_digest(code: str) -> bytes:
    return hashlib.sha256(normalise_code(code).encode()).digest()
