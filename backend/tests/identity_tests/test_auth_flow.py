"""Integration: device registration, employee selection, PIN creation, sign-in, lockout."""

from datetime import timedelta

from sqlalchemy import select, text

from identity_tests.support import PINS, Browser, bearer, make_client, new_device_code
from talkims.identity.models import Device, PinCredential
from talkims.platform.database import utcnow

# --- device registration and employee selection -----------------------------------------


def test_device_registration_sets_httponly_cookie_and_code_is_single_use(client, seeded):
    r = client.post("/api/identity/devices/register", json={"code": seeded.device_code})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["kind"] == "shared"
    assert body["organisation"]["name"] == "Acme Infra Pvt Ltd"
    assert body["site"]["code"] == "PUN"
    cookie = r.headers["set-cookie"]
    assert "talkims_device=tkd_" in cookie
    assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=strict" in cookie
    assert "tkd_" not in r.text  # the secret is only in the cookie

    with make_client() as other:
        again = other.post("/api/identity/devices/register", json={"code": seeded.device_code})
        assert again.status_code == 400
        assert again.json()["detail"]["code"] == "invalid_code"


def test_invalid_device_code(client, seeded):
    r = client.post("/api/identity/devices/register", json={"code": "AAAAA-BBBBB"})
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "invalid_code"


def test_state_changing_requests_need_the_client_header(client, seeded):
    r = client.post(
        "/api/identity/devices/register",
        json={"code": seeded.device_code},
        headers={"X-TalkIMS-Client": ""},
    )
    assert r.status_code == 403


def test_device_registration_is_rate_limited(client, seeded):
    codes = [
        client.post("/api/identity/devices/register", json={"code": "AAAAA-BBBBB"}).status_code
        for _ in range(11)
    ]
    assert codes[:10] == [400] * 10 and codes[10] == 429


def test_directory_is_hidden_from_unregistered_browsers(client, seeded):
    r = client.get("/api/identity/employees")
    assert r.status_code == 401
    assert r.json()["detail"]["code"] == "device_not_registered"


def test_employee_list_for_registered_device(browser):
    r = browser.client.get("/api/identity/employees")
    assert r.status_code == 200
    people = r.json()
    names = [p["display_name"] for p in people]
    assert "Kavita Rao" not in names  # inactive employees are not offered
    assert len(people) == 6
    # The device belongs to Pune Site: Pune employees are listed first.
    assert {p["site_name"] for p in people[:2]} == {"Pune Site"}
    assert all(p["pin_set"] is False for p in people)
    assert set(people[0]) == {
        "id",
        "display_name",
        "employee_code",
        "site_name",
        "pin_set",
        "locked_until",
    }


# --- PIN creation -------------------------------------------------------------------------


def test_first_pin_setup_signs_in_with_full_context(browser):
    r = browser.setup_pin("ACM-002")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["token_type"] == "Bearer"
    assert body["access_token"].startswith("tka_")
    ctx = body["context"]
    assert ctx["organisation"]["name"] == "Acme Infra Pvt Ltd"
    assert ctx["employee"]["display_name"] == "Ravi Kumar"
    assert ctx["employee"]["code"] == "ACM-002"
    assert ctx["home_site"]["code"] == "PUN"
    assert [(x["key"], x["site"]["code"]) for x in ctx["roles"]] == [("site_supervisor", "PUN")]
    perms = {(p["permission"], p["scope"]) for p in ctx["permissions"]}
    assert ("identity.pin.reset", "site") in perms and ("hr.leave.read", "self") in perms
    assert ctx["session"]["device_kind"] == "shared"
    assert "talkims_refresh=tkr_" in r.headers["set-cookie"]

    listed = {p["employee_code"]: p for p in browser.client.get("/api/identity/employees").json()}
    assert listed["ACM-002"]["pin_set"] is True


def test_setup_code_is_single_use(browser):
    assert browser.setup_pin("ACM-002").status_code == 200
    r = browser.setup_pin("ACM-002", "771903")
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "invalid_code"


def test_weak_pin_is_rejected_and_code_stays_valid(browser):
    r = browser.setup_pin("ACM-003", "123456")
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "weak_pin"
    assert "123456" not in r.text
    assert browser.setup_pin("ACM-003").status_code == 200


def test_setup_code_of_another_employee_is_rejected(browser):
    r = browser.client.post(
        "/api/identity/pin/setup",
        json={
            "employee_id": str(browser.seed.employee_ids["ACM-003"]),
            "setup_code": browser.seed.setup_codes["ACM-002"],
            "new_pin": "735160",
        },
    )
    assert r.status_code == 400
    assert r.json()["detail"]["attempts_remaining"] == 4


def test_login_before_pin_is_set_asks_for_setup(browser):
    r = browser.login("ACM-003")
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "pin_setup_required"


# --- PIN verification and lockout -------------------------------------------------------


def test_login_with_correct_pin(browser):
    browser.sign_in("ACM-003")
    r = browser.login("ACM-003")
    assert r.status_code == 200
    me = browser.client.get("/api/identity/session", headers=bearer(r.json()["access_token"]))
    assert me.json()["employee"]["display_name"] == "Meera Iyer"


def test_wrong_pin_counts_down_then_locks(browser, db):
    browser.sign_in("ACM-003")
    remaining = []
    for _ in range(4):
        r = browser.login("ACM-003", "999111")
        assert r.status_code == 401
        assert r.json()["detail"]["code"] == "invalid_pin"
        remaining.append(r.json()["detail"]["attempts_remaining"])
    assert remaining == [4, 3, 2, 1]

    fifth = browser.login("ACM-003", "999111")
    assert fifth.status_code == 423
    assert fifth.json()["detail"]["code"] == "employee_locked"
    assert fifth.json()["detail"]["locked_until"]

    # Locked: even the right PIN is refused, and it is not checked.
    right = browser.login("ACM-003")
    assert right.status_code == 423

    listed = {p["employee_code"]: p for p in browser.client.get("/api/identity/employees").json()}
    assert listed["ACM-003"]["locked_until"] is not None

    cred = db.get(PinCredential, browser.seed.employee_ids["ACM-003"])
    assert cred.locked_until > utcnow() + timedelta(minutes=14)
    assert cred.lockout_count == 1


def test_lock_expires_and_success_resets_counters(browser, db):
    browser.sign_in("ACM-003")
    for _ in range(5):
        browser.login("ACM-003", "999111")
    emp_id = browser.seed.employee_ids["ACM-003"]
    db.execute(
        text(
            "UPDATE pin_credentials SET locked_until = now() - interval '1 second' "
            "WHERE employee_id = :e"
        ),
        {"e": emp_id},
    )
    db.commit()
    assert browser.login("ACM-003").status_code == 200
    db.expire_all()
    cred = db.get(PinCredential, emp_id)
    assert (cred.failed_attempts, cred.lockout_count, cred.locked_until) == (0, 0, None)


def test_malformed_pin_is_a_counted_failure_not_a_free_probe(browser):
    browser.sign_in("ACM-003")
    r = browser.login("ACM-003", "abc")
    assert r.status_code == 401
    assert r.json()["detail"]["attempts_remaining"] == 4


def test_device_locks_after_failures_across_employees(browser, db):
    """Spraying guesses across many employees from one device locks the device."""
    for code in ("ACM-002", "ACM-003", "ACM-004", "ACM-005"):
        browser.sign_in(code)
    statuses = []
    for i in range(10):
        code = ("ACM-002", "ACM-003", "ACM-004", "ACM-005")[i % 4]
        statuses.append(browser.login(code, "999111").json()["detail"]["code"])
    assert statuses[:9] == ["invalid_pin"] * 9
    assert statuses[9] == "device_locked"
    r = browser.login("ACM-002")  # correct PIN, but the device is locked
    assert r.status_code == 423
    assert r.json()["detail"]["code"] == "device_locked"

    # Another registered device is unaffected.
    with make_client() as other:
        b2 = Browser(other, browser.seed)
        b2.register(new_device_code(browser.seed))
        assert b2.login("ACM-002").status_code == 200

    device = db.scalars(select(Device).where(Device.locked_until.is_not(None))).one()
    assert device.locked_until > utcnow()


def test_inactive_employee_cannot_sign_in(browser):
    r = browser.client.post(
        "/api/identity/login",
        json={"employee_id": str(browser.seed.employee_ids["ACM-007"]), "pin": "482915"},
    )
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "employee_unavailable"


def test_unknown_employee_is_a_generic_failure(browser):
    import uuid

    r = browser.client.post(
        "/api/identity/login", json={"employee_id": str(uuid.uuid4()), "pin": "482915"}
    )
    assert r.status_code == 401
    assert r.json()["detail"]["code"] == "invalid_pin"


def test_no_plaintext_pin_anywhere_in_the_database(browser, db):
    for code in PINS:
        browser.sign_in(code)
    browser.login("ACM-003", "999111")
    dump = " ".join(
        str(row)
        for table in ("pin_credentials", "audit_events", "auth_sessions", "pin_setup_codes")
        for row in db.execute(text(f"SELECT * FROM {table}")).all()
    )
    for pin in [*PINS.values(), "999111"]:
        assert pin not in dump
    hashes = db.scalars(select(PinCredential.pin_hash).where(PinCredential.pin_hash.is_not(None)))
    assert all(h.startswith("$argon2id$") for h in hashes)


def test_tenant_isolation(browser, db):
    """A device of one organisation cannot see or sign in employees of another."""
    from talkims.identity.models import Employee, Organisation

    other = Organisation(slug="globex", name="Globex Fictional Ltd")
    db.add(other)
    db.flush()
    outsider = Employee(tenant_id=other.id, employee_code="GLX-001", display_name="Outsider")
    db.add(outsider)
    db.commit()

    names = [p["display_name"] for p in browser.client.get("/api/identity/employees").json()]
    assert "Outsider" not in names
    r = browser.client.post(
        "/api/identity/login", json={"employee_id": str(outsider.id), "pin": "482915"}
    )
    assert r.status_code == 401
    assert r.json()["detail"]["code"] == "invalid_pin"
