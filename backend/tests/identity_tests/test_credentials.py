"""Unit tests: PIN policy, Argon2id hashing with pepper, tokens and one-time codes."""

from datetime import timedelta

import pytest

from talkims.identity.credentials import (
    PinHash,
    PinHasher,
    WeakPinError,
    code_digest,
    new_one_time_code,
    new_token,
    token_digest,
    validate_pin_policy,
)
from talkims.identity.pins import MAX_LOCK, _lock_duration
from talkims.identity.settings import IdentitySettings


def settings(**overrides) -> IdentitySettings:
    base = {
        "talkims_pin_argon2_time_cost": 1,
        "talkims_pin_argon2_memory_kib": 8192,
        "talkims_pin_argon2_parallelism": 1,
        "talkims_pin_pepper": "pepper-one",
    }
    return IdentitySettings(**(base | overrides))


@pytest.mark.parametrize("pin", ["482915", "602948", "100203", "998877"])
def test_acceptable_pins(pin):
    validate_pin_policy(pin)


@pytest.mark.parametrize(
    "pin",
    ["12345", "1234567", "12a456", "", "١٢٣٤٥٦", "000000", "777777", "123456", "654321", "890123"],
)
def test_rejected_pins(pin):
    with pytest.raises(WeakPinError) as e:
        validate_pin_policy(pin)
    if pin:
        assert pin not in str(e.value)  # the error never echoes the PIN


def test_hash_is_argon2id_and_never_contains_the_pin():
    hasher = PinHasher(settings())
    h = hasher.hash("482915")
    assert h.encoded.startswith("$argon2id$v=19$m=8192,t=1,p=1$")
    assert "482915" not in h.encoded
    assert h.peppered is True
    assert hasher.verify(h, "482915")
    assert not hasher.verify(h, "482916")
    # Salted: hashing the same PIN twice gives different hashes.
    assert hasher.hash("482915").encoded != h.encoded


def test_pepper_is_required_to_verify():
    h = PinHasher(settings()).hash("482915")
    assert not PinHasher(settings(talkims_pin_pepper="other-pepper")).verify(h, "482915")
    with pytest.raises(RuntimeError, match="PEPPER"):
        PinHasher(settings(talkims_pin_pepper=None)).verify(h, "482915")


def test_unpeppered_hash_still_verifies_and_needs_rehash_once_pepper_is_set():
    unpeppered = PinHasher(settings(talkims_pin_pepper=None)).hash("482915")
    assert unpeppered.peppered is False
    hasher = PinHasher(settings())
    assert hasher.verify(unpeppered, "482915")
    assert hasher.needs_rehash(unpeppered)


def test_needs_rehash_when_parameters_increase():
    old = PinHasher(settings()).hash("482915")
    stronger = PinHasher(settings(talkims_pin_argon2_time_cost=2))
    assert stronger.needs_rehash(old)
    assert not PinHasher(settings()).needs_rehash(old)


def test_corrupt_hash_is_a_failed_verification():
    assert not PinHasher(settings()).verify(PinHash("not-a-hash", True), "482915")


def test_tokens_are_prefixed_random_and_stored_as_digests():
    a, b = new_token("access"), new_token("access")
    assert a.startswith("tka_") and a != b and len(a) > 40
    assert len(token_digest(a)) == 32 and token_digest(a) != token_digest(b)


def test_one_time_codes_normalise_case_and_separators():
    code = new_one_time_code()
    assert len(code) == 11 and code[5] == "-"
    assert not set(code.replace("-", "")) & set("IO01")
    assert code_digest(code) == code_digest(code.lower().replace("-", " "))


def test_progressive_lockout_doubles_and_caps():
    assert _lock_duration(900, 1) == timedelta(minutes=15)
    assert _lock_duration(900, 2) == timedelta(minutes=30)
    assert _lock_duration(900, 3) == timedelta(hours=1)
    assert _lock_duration(900, 30) == MAX_LOCK


def test_worker_token_must_be_long():
    with pytest.raises(ValueError, match="32"):
        IdentitySettings(talkims_worker_service_token="short")
