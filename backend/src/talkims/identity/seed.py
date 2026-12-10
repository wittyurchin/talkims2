"""Seed a fictional organisation for development and tests.

    uv run python -m talkims.identity.seed

Idempotent: existing rows are kept. Every run prints a fresh device registration code
and a fresh one-time PIN setup code for each employee who has no PIN yet (older unused
codes stop working). No PINs are created here: employees choose their own on first
sign-in with their setup code, exactly as in production.

All names and data are fictional.
"""

from __future__ import annotations

import argparse
import sys
import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from talkims.identity import devices
from talkims.identity.credentials import PinHasher
from talkims.identity.models import (
    DeviceKind,
    Employee,
    EmployeeStatus,
    Organisation,
    PinCredential,
    Role,
    RoleAssignment,
    Site,
)
from talkims.identity.pins import PinService
from talkims.identity.settings import IdentitySettings, get_identity_settings
from talkims.platform.database import get_sessionmaker
from talkims.policy.catalogue import CATALOGUE, Scope
from talkims.policy.models import RolePermission

ORG = ("acme-infra", "Acme Infra Pvt Ltd")

SITES = [
    ("PUN", "Pune Site"),
    ("CHK", "Chakan Warehouse"),
    ("MUM", "Mumbai Head Office"),
]

ALL, SITE, SELF = Scope.ALL, Scope.SITE, Scope.SELF

ROLES: dict[str, tuple[str, list[tuple[str, Scope]]]] = {
    "admin": (
        "System administrator",
        [
            ("identity.directory.read", ALL),
            ("identity.employee.manage", ALL),
            ("identity.pin.reset", ALL),
            ("identity.device.register", ALL),
            ("identity.session.revoke", ALL),
        ],
    ),
    "site_supervisor": (
        "Site supervisor",
        [
            ("identity.directory.read", SITE),
            ("identity.pin.reset", SITE),
            ("identity.device.register", SITE),
            ("inventory.access", ALL),
            ("inventory.stock.read", ALL),
            ("hr.access", ALL),
            ("hr.leave.read", SELF),
        ],
    ),
    "site_engineer": (
        "Site engineer",
        [
            ("inventory.access", ALL),
            ("inventory.stock.read", SITE),
            ("hr.access", ALL),
            ("hr.leave.read", SELF),
        ],
    ),
    "accounts_executive": (
        "Accounts executive",
        [("accounts.access", ALL), ("hr.access", ALL), ("hr.leave.read", SELF)],
    ),
    "hr_manager": (
        "HR manager",
        [("identity.directory.read", ALL), ("hr.access", ALL), ("hr.leave.read", ALL)],
    ),
}

# code, name, home site, [(role, site or None)], status
EMPLOYEES = [
    ("ACM-001", "Priya Nair", "MUM", [("admin", None), ("hr_manager", None)], "active"),
    ("ACM-002", "Ravi Kumar", "PUN", [("site_supervisor", "PUN")], "active"),
    ("ACM-003", "Meera Iyer", "PUN", [("site_engineer", "PUN")], "active"),
    ("ACM-004", "Arjun Mehta", "CHK", [("site_supervisor", "CHK")], "active"),
    ("ACM-005", "Sanjay Patel", "MUM", [("accounts_executive", None)], "active"),
    ("ACM-006", "Deepak Singh", "CHK", [("site_engineer", "CHK")], "active"),
    ("ACM-007", "Kavita Rao", "PUN", [("site_engineer", "PUN")], "inactive"),
]


@dataclass
class SeedResult:
    tenant_id: uuid.UUID
    site_ids: dict[str, uuid.UUID] = field(default_factory=dict)
    employee_ids: dict[str, uuid.UUID] = field(default_factory=dict)
    setup_codes: dict[str, str] = field(default_factory=dict)  # employee code → one-time code
    device_code: str = ""


def _get_or_create(db: Session, model, defaults: dict | None = None, **keys):
    row = db.execute(select(model).filter_by(**keys)).scalar_one_or_none()
    if row is None:
        row = model(**keys, **(defaults or {}))
        db.add(row)
        db.flush()
    return row


def seed_demo(db: Session, settings: IdentitySettings, pins: PinService) -> SeedResult:
    org = _get_or_create(db, Organisation, {"name": ORG[1]}, slug=ORG[0])
    result = SeedResult(tenant_id=org.id)

    for code, name in SITES:
        site = _get_or_create(db, Site, {"name": name}, tenant_id=org.id, code=code)
        result.site_ids[code] = site.id

    roles: dict[str, Role] = {}
    for key, (name, perms) in ROLES.items():
        role = _get_or_create(db, Role, {"name": name}, tenant_id=org.id, key=key)
        roles[key] = role
        for perm, scope in perms:
            assert scope in CATALOGUE[perm].scopes, (perm, scope)
            _get_or_create(
                db, RolePermission, tenant_id=org.id, role_id=role.id, permission=perm, scope=scope
            )

    for code, name, home, assignments, status in EMPLOYEES:
        emp = _get_or_create(
            db,
            Employee,
            {"display_name": name, "home_site_id": result.site_ids[home], "status": status},
            tenant_id=org.id,
            employee_code=code,
        )
        result.employee_ids[code] = emp.id
        for role_key, site_code in assignments:
            _get_or_create(
                db,
                RoleAssignment,
                tenant_id=org.id,
                employee_id=emp.id,
                role_id=roles[role_key].id,
                site_id=result.site_ids[site_code] if site_code else None,
            )
        cred = _get_or_create(db, PinCredential, {"tenant_id": org.id}, employee_id=emp.id)
        if cred.pin_hash is None and emp.status == EmployeeStatus.ACTIVE:
            result.setup_codes[code] = pins.issue_setup_code(db, emp, issued_by=None).code

    result.device_code, _ = devices.issue_registration_code(
        db,
        settings,
        tenant_id=org.id,
        kind=DeviceKind.SHARED,
        label="Pune site tablet",
        site_id=result.site_ids["PUN"],
        issued_by=None,
    )
    db.commit()
    return result


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description=__doc__.split("\n\n")[0]).parse_args(argv)
    settings = get_identity_settings()
    pins = PinService(settings, PinHasher(settings))
    with get_sessionmaker()() as db:
        result = seed_demo(db, settings, pins)

    out = sys.stdout
    out.write(f"Seeded organisation {ORG[1]} ({ORG[0]}).\n\n")
    out.write("Device registration code (shared device, Pune Site; valid for ")
    out.write(f"{settings.talkims_device_code_ttl_seconds // 60} min, single use):\n")
    out.write(f"  {result.device_code}\n\n")
    if result.setup_codes:
        out.write("One-time PIN setup codes (each employee chooses a 6-digit PIN with it):\n")
        names = {c: n for c, n, *_ in EMPLOYEES}
        for code, setup in result.setup_codes.items():
            out.write(f"  {code}  {names[code]:<14} {setup}\n")
    else:
        out.write("Every active employee already has a PIN.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
