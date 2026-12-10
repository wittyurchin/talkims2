"""Integration: the contract a future LiveKit worker uses to obtain and validate a session."""

import json

import pytest
from sqlalchemy import text

from identity_tests.support import WORKER_TOKEN, bearer
from talkims.identity import issue_session_reference, resolve_worker_credential
from talkims.identity.errors import SessionInvalidError
from talkims.identity.models import AuthSession
from talkims.identity.sessions import resolve_access_token
from talkims.identity.settings import get_identity_settings
from talkims.platform.database import get_sessionmaker

EXCHANGE = "/internal/identity/session-references/exchange"
INTROSPECT = "/internal/identity/session-credentials/introspect"
WORKER = {"Authorization": f"Bearer {WORKER_TOKEN}"}


def _reference(browser, token: str, room: str | None = "talkims-room-1") -> str:
    """What the voice endpoint will do after sign-in: issue a reference for dispatch."""
    with get_sessionmaker()() as db:
        session = db.query(AuthSession).filter(AuthSession.ended_at.is_(None)).one()
        _, ctx = resolve_access_token(db, token, device=session.device, touch=False)
        ref = issue_session_reference(db, get_identity_settings(), ctx, room_name=room)
        db.commit()
    return ref.reference


def test_exchange_returns_credential_and_context_snapshot(browser):
    token = browser.sign_in("ACM-002")
    ref = _reference(browser, token)
    r = browser.client.post(
        EXCHANGE, json={"session_reference": ref, "room_name": "talkims-room-1"}, headers=WORKER
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["session_credential"].startswith("tkw_")
    snap = body["context"]
    assert snap["contract_version"] == 1
    assert snap["organisation"]["name"] == "Acme Infra Pvt Ltd"
    assert snap["employee"]["display_name"] == "Ravi Kumar"
    assert snap["home_site"]["code"] == "PUN"
    assert snap["entitled_specialists"] == ["inventory", "hr"]
    assert "identity.pin.reset[site]" in snap["permissions"]
    # The snapshot carries no secrets.
    dumped = json.dumps(snap)
    assert "tka_" not in dumped and "tkr_" not in dumped and "tkw_" not in dumped


def test_reference_is_single_use_and_replay_kills_it(browser):
    token = browser.sign_in("ACM-002")
    ref = _reference(browser, token)
    first = browser.client.post(
        EXCHANGE, json={"session_reference": ref, "room_name": "talkims-room-1"}, headers=WORKER
    )
    credential = first.json()["session_credential"]
    again = browser.client.post(
        EXCHANGE, json={"session_reference": ref, "room_name": "talkims-room-1"}, headers=WORKER
    )
    assert again.status_code == 401
    assert again.json()["detail"]["reason"] == "reference_replayed"
    r = browser.client.post(INTROSPECT, json={"session_credential": credential}, headers=WORKER)
    assert r.json() == {"active": False, "reason": "credential_revoked", "context": None}


def test_reference_bound_to_room(browser):
    token = browser.sign_in("ACM-002")
    ref = _reference(browser, token, room="talkims-room-1")
    r = browser.client.post(
        EXCHANGE, json={"session_reference": ref, "room_name": "other-room"}, headers=WORKER
    )
    assert r.json()["detail"]["reason"] == "room_mismatch"


def test_expired_reference(browser, db):
    token = browser.sign_in("ACM-002")
    ref = _reference(browser, token)
    db.execute(text("UPDATE worker_session_grants SET reference_expires_at = now()"))
    db.commit()
    r = browser.client.post(
        EXCHANGE, json={"session_reference": ref, "room_name": "talkims-room-1"}, headers=WORKER
    )
    assert r.json()["detail"]["reason"] == "reference_expired"


def test_internal_endpoints_require_the_worker_service_token(browser):
    token = browser.sign_in("ACM-002")
    ref = _reference(browser, token)
    for headers in ({}, bearer(token), {"Authorization": "Bearer " + "x" * 48}):
        r = browser.client.post(EXCHANGE, json={"session_reference": ref}, headers=headers)
        assert r.status_code == 401


def test_internal_endpoints_disabled_without_configuration(browser, monkeypatch):
    monkeypatch.delenv("TALKIMS_WORKER_SERVICE_TOKEN")
    get_identity_settings.cache_clear()
    r = browser.client.post(INTROSPECT, json={"session_credential": "tkw_whatever"}, headers=WORKER)
    assert r.status_code == 503


def test_credential_stops_working_when_the_session_ends(browser):
    token = browser.sign_in("ACM-002")
    ref = _reference(browser, token)
    cred = browser.client.post(
        EXCHANGE, json={"session_reference": ref, "room_name": "talkims-room-1"}, headers=WORKER
    ).json()["session_credential"]

    ok = browser.client.post(INTROSPECT, json={"session_credential": cred}, headers=WORKER)
    assert ok.json()["active"] is True

    browser.client.post("/api/identity/logout", headers=bearer(token))
    r = browser.client.post(INTROSPECT, json={"session_credential": cred}, headers=WORKER)
    assert r.json()["active"] is False
    assert r.json()["reason"] == "credential_revoked"


def test_reference_for_an_ended_session_is_refused(browser):
    token = browser.sign_in("ACM-002")
    ref = _reference(browser, token)
    browser.sign_in("ACM-003")  # switch user on the device before the worker connects
    r = browser.client.post(
        EXCHANGE, json={"session_reference": ref, "room_name": "talkims-room-1"}, headers=WORKER
    )
    assert r.status_code == 401
    assert r.json()["detail"]["reason"] == "reference_revoked"


def test_gateway_side_resolution_and_worker_activity(browser, db):
    token = browser.sign_in("ACM-002")
    ref = _reference(browser, token)
    cred = browser.client.post(
        EXCHANGE, json={"session_reference": ref, "room_name": "talkims-room-1"}, headers=WORKER
    ).json()["session_credential"]

    db.execute(text("UPDATE auth_sessions SET last_seen_at = now() - interval '150 seconds'"))
    db.commit()
    with get_sessionmaker()() as s:
        ctx = resolve_worker_credential(s, cred, record_activity_now=True)
        assert ctx.display_name == "Ravi Kumar"
        assert ctx.correlation_id is None
    db.expire_all()
    last_seen = db.scalar(text("SELECT now() - last_seen_at FROM auth_sessions"))
    assert last_seen.total_seconds() < 5  # voice activity keeps a shared-device session alive

    with get_sessionmaker()() as s, pytest.raises(SessionInvalidError):
        resolve_worker_credential(s, "tkw_forged")
