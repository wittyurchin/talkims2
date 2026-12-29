"""Identity: PIN login, lockout, sessions, permissions, persistence.

Runs against a throwaway PostgreSQL database on the local server (or PGHOST/PGUSER);
skipped if PostgreSQL isn't reachable.
"""

import secrets
from pathlib import Path
from unittest import mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from talkims.platform import database

PINS = {"ACM-001": "481537", "ACM-002": "602948", "ACM-003": "735160"}


@pytest.fixture(scope="module")
def db_name():
    name = f"talkims_test_{secrets.token_hex(4)}"
    try:
        database.create_and_migrate(name)
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"PostgreSQL not reachable: {type(e).__name__}")
    yield name
    admin = create_engine(database.database_url("postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture
def client(db_name, monkeypatch):
    from talkims import main
    from talkims.identity.seed import seed

    monkeypatch.setenv("TALKIMS_DATABASE_NAME", db_name)
    database.reset()
    with database._sessionmaker()() as db:
        db.execute(text("TRUNCATE organisations CASCADE"))  # cascades to every identity table
        db.commit()
        seed(db)
    with TestClient(main.create_app()) as c:
        c.ids = {e["code"]: e["id"] for e in c.get("/api/identity/employees").json()}
        yield c
    database.reset()


def login(c, code, pin=None, device="device-aaaa"):
    return c.post(
        "/api/identity/login",
        json={"employee_id": c.ids.get(code, code), "pin": pin or PINS[code], "device_id": device},
    )


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def sql(statement):
    with database._sessionmaker()() as db:
        db.execute(text(statement))
        db.commit()


def test_login_returns_authenticated_context(client):
    r = login(client, "ACM-002")
    assert r.status_code == 200, r.text
    ident = r.json()["identity"]
    assert ident["organisation"] == "Rachit Packaging"
    assert ident["name"] == "Ravi Kumar"
    assert ident["site"] == "Govindpura Plant"
    assert ident["roles"] == ["Production supervisor"]
    assert ident["permissions"] == ["hr.access", "inventory.access", "manuals.manage"]
    me = client.get("/api/identity/me", headers=auth(r.json()["access_token"]))
    assert me.json() == ident
    assert client.get("/api/identity/me").status_code == 401


def test_picker_hides_inactive_employees_and_they_cannot_sign_in(client):
    assert "ACM-005" not in client.ids
    with database._sessionmaker()() as db:
        from sqlalchemy import select

        from talkims.models.identity import Employee

        kavita = db.scalar(select(Employee.id).where(Employee.code == "ACM-005"))
    assert login(client, str(kavita), "264019").status_code == 403


def test_wrong_pin_then_lockout(client):
    left = [login(client, "ACM-003", "000000").json()["detail"]["attempts_left"] for _ in range(4)]
    assert left == [4, 3, 2, 1]
    fifth = login(client, "ACM-003", "000000")
    assert fifth.status_code == 423 and fifth.json()["detail"]["locked_until"]
    assert login(client, "ACM-003").status_code == 423  # right PIN still refused while locked


def test_after_lock_expires_wrong_pin_is_still_wrong(client):
    for _ in range(5):
        login(client, "ACM-003", "000000")
    sql("UPDATE employees SET locked_until = now() - interval '1 second'")
    assert login(client, "ACM-003", "000000").status_code == 401
    assert login(client, "ACM-003").status_code == 200


def test_refresh_rotates_tokens(client):
    first = login(client, "ACM-002").json()
    r = client.post("/api/identity/refresh", json={"refresh_token": first["refresh_token"]})
    assert r.status_code == 200
    assert client.get("/api/identity/me", headers=auth(first["access_token"])).status_code == 401
    assert client.get("/api/identity/me", headers=auth(r.json()["access_token"])).status_code == 200


def test_access_token_expiry_and_session_expiry(client):
    tokens = login(client, "ACM-002").json()
    sql("UPDATE auth_sessions SET access_expires_at = now()")
    r = client.get("/api/identity/me", headers=auth(tokens["access_token"]))
    assert r.json()["detail"]["code"] == "token_expired"
    sql("UPDATE auth_sessions SET expires_at = now()")
    r = client.post("/api/identity/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert r.json()["detail"]["code"] == "signed_out"


def test_logout(client):
    token = login(client, "ACM-002").json()["access_token"]
    assert client.post("/api/identity/logout", headers=auth(token)).status_code == 204
    assert client.get("/api/identity/me", headers=auth(token)).status_code == 401


def test_switching_employee_on_a_device_signs_out_the_previous_one(client):
    ravi = login(client, "ACM-002").json()["access_token"]
    other_device = login(client, "ACM-001", device="device-bbbb").json()["access_token"]
    login(client, "ACM-003")  # Meera signs in on Ravi's device
    assert client.get("/api/identity/me", headers=auth(ravi)).status_code == 401
    assert client.get("/api/identity/me", headers=auth(other_device)).status_code == 200


def test_admin_pin_reset_is_permission_checked(client):
    meera = login(client, "ACM-003").json()["access_token"]
    ravi = login(client, "ACM-002", device="device-bbbb").json()["access_token"]
    target = f"/api/identity/employees/{client.ids['ACM-003']}/pin"
    assert client.post(target, json={"pin": "112358"}, headers=auth(ravi)).status_code == 403

    admin = login(client, "ACM-001", device="device-cccc").json()["access_token"]
    assert client.post(target, json={"pin": "112358"}, headers=auth(admin)).status_code == 204
    assert client.get("/api/identity/me", headers=auth(meera)).status_code == 401  # signed out
    assert login(client, "ACM-003").status_code == 401  # old PIN
    assert login(client, "ACM-003", "112358").status_code == 200


def test_pins_are_only_stored_as_argon2id_hashes(client):
    with database._sessionmaker()() as db:
        hashes = db.scalars(text("SELECT pin_hash FROM employees")).all()
    assert all(h.startswith("$argon2id$") for h in hashes)
    assert not any(pin in " ".join(hashes) for pin in PINS.values())


def test_sessions_survive_an_api_restart(client):
    token = login(client, "ACM-002").json()["access_token"]
    database.reset()  # drop the connection pool, as a new process would start without one
    from talkims import main

    with TestClient(main.create_app()) as restarted:
        assert restarted.get("/api/identity/me", headers=auth(token)).status_code == 200


def test_each_worktree_gets_its_own_database():
    names = set()
    for root in ("/r/talkims", "/r/talkims/.claude/worktrees/a", "/r/talkims/.claude/worktrees/b"):
        fake = Path(root) / "backend/src/talkims/platform/database.py"
        with mock.patch.object(database, "__file__", str(fake)), mock.patch.dict("os.environ"):
            import os

            os.environ.pop("TALKIMS_DATABASE_NAME", None)
            names.add(database.database_name())
    assert len(names) == 3
