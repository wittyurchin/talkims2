"""Integration: session tokens, refresh rotation, expiry, revocation, switching, restart."""

from sqlalchemy import select, text

from identity_tests.support import Browser, bearer, make_client, new_device_code
from talkims.audit.models import AuditEvent
from talkims.identity.models import AuthSession
from talkims.platform import database


def _session_row(db, token_owner_emp_id) -> AuthSession:
    db.expire_all()
    return db.scalars(
        select(AuthSession)
        .where(AuthSession.employee_id == token_owner_emp_id)
        .order_by(AuthSession.created_at.desc())
    ).first()


def test_session_endpoint_returns_context(browser):
    token = browser.sign_in("ACM-001")
    r = browser.client.get("/api/identity/session", headers=bearer(token))
    assert r.status_code == 200
    ctx = r.json()
    assert ctx["employee"]["display_name"] == "Priya Nair"
    assert {r["key"] for r in ctx["roles"]} == {"admin", "hr_manager"}
    assert ctx["home_site"]["code"] == "MUM"
    assert ctx["session"]["idle_timeout_seconds"] == 180  # shared device


def test_access_token_requires_bearer_and_the_same_device(browser):
    token = browser.sign_in("ACM-002")
    assert browser.client.get("/api/identity/session").status_code == 401
    bad = browser.client.get("/api/identity/session", headers=bearer("tka_nope"))
    assert bad.json()["detail"]["reason"] == "unknown_token"

    # Same token from a different registered device is refused.
    with make_client() as other:
        Browser(other, browser.seed).register(new_device_code(browser.seed))
        r = other.get("/api/identity/session", headers=bearer(token))
        assert r.status_code == 401
        assert r.json()["detail"]["reason"] == "device_mismatch"

    # And from a browser with no device credential at all.
    with make_client() as bare:
        assert bare.get("/api/identity/session", headers=bearer(token)).status_code == 401


def test_refresh_rotates_both_tokens(browser):
    old_access = browser.sign_in("ACM-002")
    old_refresh = browser.client.cookies.get("talkims_refresh")
    r = browser.client.post("/api/identity/session/refresh")
    assert r.status_code == 200, r.text
    new_access = r.json()["access_token"]
    assert new_access != old_access
    assert browser.client.cookies.get("talkims_refresh") != old_refresh

    assert (
        browser.client.get("/api/identity/session", headers=bearer(new_access)).status_code == 200
    )
    assert (
        browser.client.get("/api/identity/session", headers=bearer(old_access)).status_code == 401
    )


def test_refresh_token_replay_ends_the_session(browser, db):
    browser.sign_in("ACM-002")
    stolen = browser.client.cookies.get("talkims_refresh")
    r = browser.client.post("/api/identity/session/refresh")
    current_access = r.json()["access_token"]

    # The rotated-out token comes back (e.g. copied by an attacker).
    jar = browser.client.cookies
    jar.delete("talkims_refresh")
    jar.set("talkims_refresh", stolen, path="/api/identity")
    replay = browser.client.post("/api/identity/session/refresh")
    assert replay.status_code == 401
    assert replay.json()["detail"]["reason"] == "refresh_reuse"

    # The legitimate holder is signed out too.
    r = browser.client.get("/api/identity/session", headers=bearer(current_access))
    assert r.json()["detail"]["reason"] == "refresh_reuse"
    assert _session_row(db, browser.seed.employee_ids["ACM-002"]).end_reason == "refresh_reuse"


def test_expired_access_token_can_be_refreshed(browser, db):
    token = browser.sign_in("ACM-002")
    db.execute(text("UPDATE auth_sessions SET access_expires_at = now() - interval '1 second'"))
    db.commit()
    r = browser.client.get("/api/identity/session", headers=bearer(token))
    assert r.json()["detail"]["reason"] == "access_token_expired"
    assert browser.client.post("/api/identity/session/refresh").status_code == 200


def test_idle_timeout_ends_the_session(browser, db):
    token = browser.sign_in("ACM-002")
    db.execute(text("UPDATE auth_sessions SET last_seen_at = now() - interval '181 seconds'"))
    db.commit()
    r = browser.client.get("/api/identity/session", headers=bearer(token))
    assert r.status_code == 401
    assert r.json()["detail"]["reason"] == "idle"
    # Refresh cannot revive it.
    assert browser.client.post("/api/identity/session/refresh").status_code == 401
    assert _session_row(db, browser.seed.employee_ids["ACM-002"]).end_reason == "idle"


def test_absolute_expiry_ends_the_session(browser, db):
    token = browser.sign_in("ACM-002")
    db.execute(text("UPDATE auth_sessions SET absolute_expires_at = now() - interval '1 second'"))
    db.commit()
    r = browser.client.get("/api/identity/session", headers=bearer(token))
    assert r.json()["detail"]["reason"] == "expired"


def test_activity_extends_idle_but_reading_does_not(browser, db):
    token = browser.sign_in("ACM-002")
    db.execute(text("UPDATE auth_sessions SET last_seen_at = now() - interval '120 seconds'"))
    db.commit()
    emp = browser.seed.employee_ids["ACM-002"]

    browser.client.get("/api/identity/session", headers=bearer(token))
    before = _session_row(db, emp).last_seen_at
    browser.client.post("/api/identity/session/refresh")
    assert _session_row(db, emp).last_seen_at == before  # passive: unchanged

    token = browser.client.post("/api/identity/session/refresh").json()["access_token"]
    r = browser.client.post("/api/identity/session/activity", headers=bearer(token))
    assert r.status_code == 204
    assert _session_row(db, emp).last_seen_at > before


def test_logout_revokes_tokens_and_clears_cookie(browser, db):
    token = browser.sign_in("ACM-002")
    r = browser.client.post("/api/identity/logout", headers=bearer(token))
    assert r.status_code == 204
    assert 'talkims_refresh=""' in r.headers["set-cookie"] or "Max-Age=0" in r.headers["set-cookie"]
    me = browser.client.get("/api/identity/session", headers=bearer(token))
    assert me.json()["detail"]["reason"] == "logout"
    assert _session_row(db, browser.seed.employee_ids["ACM-002"]).end_reason == "logout"


def test_logout_works_with_only_the_refresh_cookie(browser, db):
    browser.sign_in("ACM-002")
    assert browser.client.post("/api/identity/logout").status_code == 204
    assert _session_row(db, browser.seed.employee_ids["ACM-002"]).end_reason == "logout"


def test_switching_employee_ends_the_previous_session_on_the_device(browser, db):
    ravi = browser.sign_in("ACM-002")
    meera = browser.sign_in("ACM-003")
    r = browser.client.get("/api/identity/session", headers=bearer(ravi))
    assert r.json()["detail"]["reason"] == "switched"
    me = browser.client.get("/api/identity/session", headers=bearer(meera))
    assert me.json()["employee"]["display_name"] == "Meera Iyer"
    active = db.scalars(select(AuthSession).where(AuthSession.ended_at.is_(None))).all()
    assert len(active) == 1


def test_personal_device_gets_longer_session(client, seeded):
    b = Browser(client, seeded)
    b.register(new_device_code(seeded, kind="personal", site=None))
    token = b.sign_in("ACM-005")
    ctx = client.get("/api/identity/session", headers=bearer(token)).json()
    assert ctx["session"]["device_kind"] == "personal"
    assert ctx["session"]["idle_timeout_seconds"] == 1800


def test_auth_events_are_audited(browser, db):
    browser.sign_in("ACM-002")
    browser.login("ACM-002", "999111")
    browser.client.post("/api/identity/logout")
    events = [
        (e.event_type, e.outcome) for e in db.scalars(select(AuditEvent).order_by(AuditEvent.id))
    ]
    for expected in [
        ("device.register", "ok"),
        ("pin.setup", "ok"),
        ("session.created", "ok"),
        ("auth.login", "failed"),
        ("session.ended", "logout"),
    ]:
        assert expected in events


def test_audit_log_is_append_only(browser, db):
    import pytest
    from sqlalchemy.exc import DBAPIError

    browser.sign_in("ACM-002")
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text("UPDATE audit_events SET outcome = 'tampered'"))
    db.rollback()
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text("DELETE FROM audit_events"))
    db.rollback()


def test_restart_keeps_employees_sessions_and_lockouts(browser, db):
    """Everything is in PostgreSQL: a new app process sees the same state."""
    token = browser.sign_in("ACM-002")
    browser.sign_in("ACM-003")  # switches away from Ravi on this device
    token = browser.login("ACM-002").json()["access_token"]
    for _ in range(5):
        browser.login("ACM-003", "999111")  # lock Meera
    cookies = dict(browser.client.cookies)

    # Simulated restart: drop every pool and cached object, build a new app.
    database.reset_database_state()
    from talkims.identity import api as identity_api
    from talkims.identity import settings as identity_settings

    identity_settings.get_identity_settings.cache_clear()
    identity_api.get_pin_service.cache_clear()

    with make_client() as restarted:
        for k, v in cookies.items():
            restarted.cookies.set(k, v)
        me = restarted.get("/api/identity/session", headers=bearer(token))
        assert me.status_code == 200, me.text
        assert me.json()["employee"]["display_name"] == "Ravi Kumar"
        assert restarted.post("/api/identity/session/refresh").status_code == 200
        people = {p["employee_code"]: p for p in restarted.get("/api/identity/employees").json()}
        assert len(people) == 6
        assert people["ACM-003"]["locked_until"] is not None
        assert Browser(restarted, browser.seed).login("ACM-003").status_code == 423
