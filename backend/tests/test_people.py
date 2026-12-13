"""People tab: onboarding an employee into TalkIMS, InvenTree and Horilla HR at once.

test_onboarding_creates_every_account needs the running InvenTree and Horilla stacks
(deploy/inventree, deploy/horilla with horilla-accounts); it is skipped without them.
"""

import asyncio

import httpx
import pytest
from test_hr import _balance, horilla  # noqa: F401
from test_identity import auth, client, db_name, login  # noqa: F401  (shared fixtures)
from test_inventory import inventree  # noqa: F401

from talkims import horilla as hr
from talkims.platform.config import get_horilla_settings, get_inventree_settings
from talkims.routes import people


def admin(client):  # noqa: F811
    return auth(login(client, "ACM-001").json()["access_token"])


def test_only_an_admin_onboards(client):  # noqa: F811
    assert client.get("/api/people").status_code == 401
    ravi = auth(login(client, "ACM-002").json()["access_token"])
    assert client.get("/api/people", headers=ravi).status_code == 403
    new = {"name": "Asha Verma", "pin": "112233"}
    assert client.post("/api/people", json=new, headers=ravi).status_code == 403


def test_a_person_is_added_even_if_the_other_systems_are_down(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("INVENTREE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("HORILLA_ACCOUNTS_URL", "http://127.0.0.1:9")
    get_inventree_settings.cache_clear()
    get_horilla_settings.cache_clear()
    try:
        bad = client.post("/api/people", json={"name": "Asha", "pin": "12"}, headers=admin(client))
        assert bad.status_code == 422  # a PIN is 6 digits
        r = client.post(
            "/api/people", json={"name": " Asha  Verma ", "pin": "112233"}, headers=admin(client)
        ).json()
        assert (r["code"], r["name"], r["has_pin"]) == ("ACM-006", "Asha Verma", True)
        assert r["accounts"] == {"inventree": None, "hr": None}  # unknown: unreachable
        assert set(r["errors"]) == {"inventree", "hr"}  # the page offers a retry
        client.ids["ACM-006"] = r["id"]
        assert login(client, "ACM-006", "112233").status_code == 200  # her PIN works
    finally:
        get_inventree_settings.cache_clear()
        get_horilla_settings.cache_clear()


def test_onboarding_creates_every_account(client, inventree, horilla):  # noqa: F811
    s = get_inventree_settings()
    try:
        httpx.get(f"{get_horilla_settings().horilla_accounts_url}/employees", timeout=3)
    except httpx.HTTPError as e:
        pytest.skip(f"needs horilla-accounts (deploy/horilla): {e}")
    password = get_horilla_settings().horilla_password.get_secret_value()
    me = f"{s.inventree_url}/api/user/me/"
    head = admin(client)

    r = client.post(
        "/api/people", json={"name": "Asha Verma", "pin": "112233"}, headers=head
    ).json()
    assert r["errors"] == {} and r["accounts"] == {"inventree": True, "hr": True}, r
    code = r["code"]
    try:
        # Her own login works in each system, under her employee code.
        assert httpx.get(me, auth=(code.lower(), password)).json()["username"] == code.lower()
        hr._tokens.clear()  # and Shruti reads her full yearly leave, as her, over MCP
        assert _balance(code) == {"Casual Leave": 12, "Sick Leave": 8, "Earned Leave": 18}
        listed = client.get("/api/people", headers=head).json()["people"]
        assert {p["code"]: p["accounts"] for p in listed}[code] == {"inventree": True, "hr": True}
        # Retrying is harmless: nothing is created twice.
        again = client.post(f"/api/people/{r['id']}/accounts", headers=head).json()
        assert again["errors"] == {} and again["accounts"] == {"inventree": True, "hr": True}
    finally:
        assert client.delete(f"/api/people/{r['id']}", headers=head).status_code == 204
    # Removed: her logins are switched off everywhere.
    assert httpx.get(me, auth=(code.lower(), password)).status_code in (401, 403)
    hr._tokens.clear()
    with pytest.raises(Exception, match="no account"):
        asyncio.run(hr.sign_in(code))


def test_next_code_follows_the_highest():
    class Db:
        def scalars(self, _):
            return ["ACM-001", "ACM-012", "NEW-3F2A", "ACM-005"]

    assert people._next_code(Db(), None) == "ACM-013"
