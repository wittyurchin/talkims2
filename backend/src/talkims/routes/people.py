"""People tab: onboard an employee once, and they exist everywhere they work.

Adding a person gives them the next employee code (ACM-006), their PIN (stored only as an
Argon2id hash) and an account under that code in InvenTree and in Horilla HR, both with the
employees' demo password ($HORILLA_PASSWORD). Only an admin may do it (backend check).
If InvenTree or Horilla is down, the person is still added and the page offers a retry.
"""

import re
import uuid

import httpx
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from talkims.identity import service
from talkims.models.identity import AuthSession, Employee, Role, Site
from talkims.platform.config import get_horilla_settings, get_inventree_settings
from talkims.platform.database import get_db
from talkims.routes.identity import current_session

router = APIRouter(prefix="/api/people", tags=["people"])
SYSTEMS = ("inventree", "hr")
GROUP = "Employees"  # InvenTree group: may view everything


def admin(s: AuthSession = Depends(current_session)) -> service.Identity:
    identity = service.identity_of(s)
    service.require(identity, "people.manage")
    return identity


# --- the other systems -------------------------------------------------------------------


def _inventree() -> httpx.Client:
    s = get_inventree_settings()
    auth = (s.inventree_user, s.inventree_password.get_secret_value())
    return httpx.Client(base_url=s.inventree_url, auth=auth, timeout=10)


def _horilla() -> httpx.Client:
    s = get_horilla_settings()
    token = s.horilla_mcp_token.get_secret_value()
    return httpx.Client(
        base_url=s.horilla_accounts_url, headers={"Authorization": f"Bearer {token}"}, timeout=20
    )


def _ok(r: httpx.Response) -> dict | list:
    if r.status_code >= 400:
        raise httpx.HTTPError(f"{r.request.method} {r.request.url.path}: {r.status_code} {r.text}")
    return r.json() if r.content else {}


def _rows(body: dict | list) -> list[dict]:
    """InvenTree lists come paged ({"results": [...]}) or plain, depending on the call."""
    return body["results"] if isinstance(body, dict) else body


def _users(http: httpx.Client) -> dict[str, dict]:
    return {u["username"].upper(): u for u in _rows(_ok(http.get("/api/user/")))}


def _group(http: httpx.Client) -> int:
    """The InvenTree group employees join, made once with view rights on everything."""
    groups = _rows(_ok(http.get("/api/user/group/")))
    if found := [g for g in groups if g["name"] == GROUP]:
        return found[0]["pk"]
    group = _ok(http.post("/api/user/group/", json={"name": GROUP}))
    for rule in _rows(_ok(http.get("/api/user/ruleset/", params={"group": group["pk"]}))):
        _ok(http.patch(f"/api/user/ruleset/{rule['pk']}/", json={"can_view": True}))
    return group["pk"]


def _inventree_account(e: Employee) -> None:
    first, _, last = e.name.partition(" ")
    password = get_horilla_settings().horilla_password.get_secret_value()
    with _inventree() as http:
        user = _users(http).get(e.code)
        if user is None:
            user = _ok(http.post("/api/user/", json={
                "username": e.code.lower(), "first_name": first, "last_name": last,
                "email": f"{e.code.lower()}@acme.example",
            }))  # fmt: skip
        _ok(http.patch(f"/api/user/{user['pk']}/", json={
            "is_active": True, "group_ids": [_group(http)]}))  # fmt: skip
        _ok(http.put(f"/api/user/{user['pk']}/set-password/", json={
            "password": password, "override_warning": True}))  # fmt: skip


def _hr_account(e: Employee) -> None:
    with _horilla() as http:
        _ok(http.put(f"/employees/{e.code}", json={"name": e.name}))


def _provision(e: Employee) -> dict[str, str]:
    """Create whatever accounts are missing; {system: error} for the ones that failed."""
    errors = {}
    for system, make in (("inventree", _inventree_account), ("hr", _hr_account)):
        try:
            make(e)
        except (httpx.HTTPError, KeyError) as err:
            errors[system] = str(err)
    return errors


def _deactivate(e: Employee) -> None:
    with _inventree() as http:
        if user := _users(http).get(e.code):
            _ok(http.patch(f"/api/user/{user['pk']}/", json={"is_active": False}))
    with _horilla() as http:
        _ok(http.delete(f"/employees/{e.code}"))


def _accounts() -> dict[str, set[str] | None]:
    """Employee codes with an active account in each system; None if it can't be reached."""
    found: dict[str, set[str] | None] = {}
    try:
        with _inventree() as http:
            found["inventree"] = {c for c, u in _users(http).items() if u["is_active"]}
    except (httpx.HTTPError, KeyError):
        found["inventree"] = None
    try:
        with _horilla() as http:
            found["hr"] = set(_ok(http.get("/employees"))["codes"])
    except (httpx.HTTPError, KeyError):
        found["hr"] = None
    return found


# --- the API -----------------------------------------------------------------------------


class NewPerson(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    role_id: uuid.UUID | None = None
    site_id: uuid.UUID | None = None
    pin: str = Field(max_length=16, repr=False)


def _person(e: Employee, accounts: dict, errors: dict | None = None) -> dict:
    return {
        "id": e.id, "name": e.name, "code": e.code, "has_pin": e.pin_hash is not None,
        "pin": e.pin,
        "role": ", ".join(r.name for r in e.roles) or None,
        "site": e.site.name if e.site else None,
        "accounts": {
            s: None if accounts[s] is None else e.code in accounts[s] for s in SYSTEMS
        },
        "errors": errors or {},
    }  # fmt: skip


@router.get("")
def people(who: service.Identity = Depends(admin), db: Session = Depends(get_db)) -> dict:
    rows = db.scalars(
        select(Employee)
        .where(Employee.tenant_id == who.tenant_id, Employee.active)
        .order_by(Employee.code)
    )
    accounts = _accounts()
    return {
        "people": [_person(e, accounts) for e in rows],
        "roles": [
            {"id": r.id, "name": r.name}
            for r in db.scalars(select(Role).where(Role.tenant_id == who.tenant_id))
        ],
        "sites": [
            {"id": s.id, "name": s.name}
            for s in db.scalars(select(Site).where(Site.tenant_id == who.tenant_id))
        ],
    }


def _next_code(db: Session, tenant_id: uuid.UUID) -> str:
    codes = db.scalars(select(Employee.code).where(Employee.tenant_id == tenant_id))
    numbers = [int(m[1]) for c in codes if (m := re.fullmatch(r"ACM-(\d+)", c))]
    return f"ACM-{max(numbers, default=0) + 1:03d}"


@router.post("")
def add(
    body: NewPerson, who: service.Identity = Depends(admin), db: Session = Depends(get_db)
) -> dict:
    e = Employee(
        tenant_id=who.tenant_id,
        code=_next_code(db, who.tenant_id),
        name=" ".join(body.name.split()),
        site_id=body.site_id,
        pin_hash=service.hash_pin(body.pin),
        pin=body.pin,
        roles=[db.get(Role, body.role_id)] if body.role_id else [],
    )
    db.add(e)
    db.commit()
    errors = _provision(e)
    return _person(e, _accounts(), errors)


def _employee(db: Session, who: service.Identity, employee_id: uuid.UUID) -> Employee:
    e = db.get(Employee, employee_id)
    if e is None or e.tenant_id != who.tenant_id:
        raise HTTPException(404, "No such person.")
    return e


@router.post("/{employee_id}/accounts")
def retry_accounts(
    employee_id: uuid.UUID, who: service.Identity = Depends(admin), db: Session = Depends(get_db)
) -> dict:
    e = _employee(db, who, employee_id)
    errors = _provision(e)
    return _person(e, _accounts(), errors)


@router.delete("/{employee_id}", status_code=204)
def remove(
    employee_id: uuid.UUID, who: service.Identity = Depends(admin), db: Session = Depends(get_db)
) -> Response:
    """Remove a person for good: their voice samples and sign-in sessions go too, and their
    InvenTree and Horilla logins are deactivated (their records there stay). Their call
    transcripts stay, without the name."""
    e = _employee(db, who, employee_id)
    if e.id == who.employee_id:
        raise HTTPException(409, "You can't remove yourself.")
    try:
        _deactivate(e)
    except (httpx.HTTPError, KeyError) as err:
        raise HTTPException(502, f"Couldn't deactivate their accounts: {err}") from err
    db.execute(delete(AuthSession).where(AuthSession.employee_id == e.id))
    db.delete(e)  # samples cascade; role assignments are removed with it
    db.commit()
    return Response(status_code=204)
