"""Integration: permission-checked administration (PIN reset, status, devices, revoke)."""

from sqlalchemy import select

from identity_tests.support import Browser, bearer, make_client, new_device_code
from talkims.audit.models import AuditEvent


def _id(browser, code: str) -> str:
    return str(browser.seed.employee_ids[code])


def test_employee_without_permission_is_denied_and_audited(browser, db):
    token = browser.sign_in("ACM-003")  # Meera, site engineer
    r = browser.client.post(
        f"/api/identity/admin/employees/{_id(browser, 'ACM-002')}/pin-reset", headers=bearer(token)
    )
    assert r.status_code == 403
    detail = r.json()["detail"]
    assert detail == {
        "code": "permission_denied",
        "message": "You do not have permission to do that.",
        "permission": "identity.pin.reset",
        "reason": "not_granted",
    }
    denial = db.scalars(
        select(AuditEvent).where(AuditEvent.event_type == "permission.denied")
    ).one()
    assert denial.outcome == "not_granted"
    assert str(denial.actor_employee_id) == _id(browser, "ACM-003")
    assert denial.details["permission"] == "identity.pin.reset"


def test_site_scoped_admin_can_reset_only_their_site(browser):
    browser.sign_in("ACM-003")  # Meera (Pune) gets a PIN first
    token = browser.sign_in("ACM-002")  # Ravi, site supervisor at Pune
    ok = browser.client.post(
        f"/api/identity/admin/employees/{_id(browser, 'ACM-003')}/pin-reset", headers=bearer(token)
    )
    assert ok.status_code == 200, ok.text
    denied = browser.client.post(
        f"/api/identity/admin/employees/{_id(browser, 'ACM-004')}/pin-reset", headers=bearer(token)
    )
    assert denied.status_code == 403
    assert denied.json()["detail"]["reason"] == "out_of_scope"


def test_admin_pin_reset_flow(browser, db):
    meera_token = browser.sign_in("ACM-003")
    for _ in range(5):
        browser.login("ACM-003", "999111")  # locked out

    with make_client() as admin_client:
        admin = Browser(admin_client, browser.seed)
        admin.register(new_device_code(browser.seed, kind="personal", site=None))
        token = admin.sign_in("ACM-001")  # Priya, admin
        r = admin_client.post(
            f"/api/identity/admin/employees/{_id(browser, 'ACM-003')}/pin-reset",
            headers=bearer(token),
        )
    assert r.status_code == 200, r.text
    setup_code = r.json()["setup_code"]
    assert len(setup_code) == 11

    # Meera's sessions are gone, the lockout is cleared, and the old PIN no longer works.
    me = browser.client.get("/api/identity/session", headers=bearer(meera_token))
    assert me.json()["detail"]["reason"] == "pin_reset"
    assert browser.login("ACM-003").json()["detail"]["code"] == "pin_setup_required"

    browser.seed.setup_codes["ACM-003"] = setup_code
    assert browser.setup_pin("ACM-003", "264019").status_code == 200

    reset = db.scalars(select(AuditEvent).where(AuditEvent.event_type == "pin.reset")).one()
    assert str(reset.actor_employee_id) == _id(browser, "ACM-001")
    assert setup_code not in str(reset.details)


def test_deactivation_revokes_sessions_and_blocks_sign_in(browser):
    meera = browser.sign_in("ACM-003")
    with make_client() as admin_client:
        admin = Browser(admin_client, browser.seed)
        admin.register(new_device_code(browser.seed))
        token = admin.sign_in("ACM-001")
        r = admin_client.post(
            f"/api/identity/admin/employees/{_id(browser, 'ACM-003')}/status",
            json={"status": "inactive"},
            headers=bearer(token),
        )
        assert r.status_code == 200
        assert r.json()["status"] == "inactive"
        self_off = admin_client.post(
            f"/api/identity/admin/employees/{_id(browser, 'ACM-001')}/status",
            json={"status": "inactive"},
            headers=bearer(token),
        )
        assert self_off.status_code == 403

    me = browser.client.get("/api/identity/session", headers=bearer(meera))
    assert me.json()["detail"]["reason"] == "employee_inactive"
    assert browser.login("ACM-003").status_code == 403
    names = [p["employee_code"] for p in browser.client.get("/api/identity/employees").json()]
    assert "ACM-003" not in names


def test_admin_directory_is_filtered_by_scope(browser):
    token = browser.sign_in("ACM-002")  # Ravi: directory.read at Pune only
    r = browser.client.get("/api/identity/admin/employees", headers=bearer(token))
    assert r.status_code == 200
    assert {e["home_site"]["code"] for e in r.json()} == {"PUN"}
    assert "Kavita Rao" in [e["display_name"] for e in r.json()]  # admins see inactive too

    token = browser.sign_in("ACM-001")
    assert (
        len(browser.client.get("/api/identity/admin/employees", headers=bearer(token)).json()) == 7
    )

    token = browser.sign_in("ACM-005")  # Sanjay: no directory permission
    assert (
        browser.client.get("/api/identity/admin/employees", headers=bearer(token)).status_code
        == 403
    )


def test_device_codes_respect_site_scope(browser):
    token = browser.sign_in("ACM-002")  # Ravi: device.register at Pune
    pune = browser.client.post(
        "/api/identity/admin/device-codes",
        json={"kind": "shared", "label": "Pune gate", "site_id": str(browser.seed.site_ids["PUN"])},
        headers=bearer(token),
    )
    assert pune.status_code == 200
    org_wide = browser.client.post(
        "/api/identity/admin/device-codes",
        json={"kind": "personal", "label": "Laptop"},
        headers=bearer(token),
    )
    assert org_wide.status_code == 403

    with make_client() as new_device:
        Browser(new_device, browser.seed).register(pune.json()["registration_code"])
        assert new_device.get("/api/identity/device").json()["label"] == "Pune gate"


def test_admin_revokes_all_sessions_of_an_employee(browser):
    meera = browser.sign_in("ACM-003")
    with make_client() as admin_client:
        admin = Browser(admin_client, browser.seed)
        admin.register(new_device_code(browser.seed))
        token = admin.sign_in("ACM-001")
        r = admin_client.post(
            f"/api/identity/admin/employees/{_id(browser, 'ACM-003')}/sessions/revoke",
            headers=bearer(token),
        )
    assert r.json() == {"sessions_revoked": 1}
    me = browser.client.get("/api/identity/session", headers=bearer(meera))
    assert me.json()["detail"]["reason"] == "admin_revoked"


def test_role_changes_apply_to_live_sessions(browser, db):
    """The context is rebuilt from the store on every request, not frozen at sign-in."""
    from talkims.identity.models import Role, RoleAssignment

    token = browser.sign_in("ACM-005")  # Sanjay: no pin-reset permission
    target = f"/api/identity/admin/employees/{_id(browser, 'ACM-003')}/pin-reset"
    assert browser.client.post(target, headers=bearer(token)).status_code == 403

    admin_role = db.scalars(select(Role).where(Role.key == "admin")).one()
    db.add(
        RoleAssignment(
            tenant_id=browser.seed.tenant_id,
            employee_id=browser.seed.employee_ids["ACM-005"],
            role_id=admin_role.id,
        )
    )
    db.commit()
    assert browser.client.post(target, headers=bearer(token)).status_code == 200
