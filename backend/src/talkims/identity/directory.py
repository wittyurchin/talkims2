"""Employee directory: login picker, admin listing, active/inactive status."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from talkims.audit import service as audit
from talkims.identity.context import RequestContext
from talkims.identity.errors import NotFoundError
from talkims.identity.models import (
    Device,
    Employee,
    EmployeeStatus,
    PinCredential,
    SessionEndReason,
)
from talkims.identity.sessions import revoke_employee_sessions
from talkims.platform.database import utcnow
from talkims.policy import Target, covered_site_ids, enforce


@dataclass(frozen=True)
class LoginCandidate:
    employee_id: uuid.UUID
    display_name: str
    employee_code: str
    site_name: str | None
    pin_set: bool
    locked_until: datetime | None


def login_candidates(db: Session, device: Device) -> list[LoginCandidate]:
    """Active employees of the device's tenant; the device's own site first."""
    now = utcnow()
    rows = db.execute(
        select(Employee, PinCredential)
        .outerjoin(PinCredential, PinCredential.employee_id == Employee.id)
        .where(Employee.tenant_id == device.tenant_id, Employee.status == EmployeeStatus.ACTIVE)
    ).all()

    def sort_key(row: tuple[Employee, PinCredential | None]) -> tuple[bool, str]:
        emp = row[0]
        return (device.site_id is not None and emp.home_site_id != device.site_id, emp.display_name)

    out = []
    for emp, cred in sorted(rows, key=sort_key):
        locked = (
            cred.locked_until if cred and cred.locked_until and cred.locked_until > now else None
        )
        out.append(
            LoginCandidate(
                employee_id=emp.id,
                display_name=emp.display_name,
                employee_code=emp.employee_code,
                site_name=emp.home_site.name if emp.home_site else None,
                pin_set=bool(cred and cred.pin_hash),
                locked_until=locked,
            )
        )
    return out


def get_employee(db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID) -> Employee:
    emp = db.execute(
        select(Employee).where(Employee.id == employee_id, Employee.tenant_id == tenant_id)
    ).scalar_one_or_none()
    if emp is None:
        raise NotFoundError("Unknown employee.")
    return emp


def employee_target(emp: Employee) -> Target:
    return Target(tenant_id=emp.tenant_id, employee_id=emp.id, site_id=emp.home_site_id)


def admin_directory(db: Session, ctx: RequestContext) -> list[Employee]:
    enforce(db, ctx, "identity.directory.read", session_id=ctx.session_id)
    q = select(Employee).where(Employee.tenant_id == ctx.tenant_id)
    sites = covered_site_ids(ctx, "identity.directory.read")
    if sites is not None:
        q = q.where(Employee.home_site_id.in_(sites))
    return list(db.scalars(q.order_by(Employee.display_name)))


def set_employee_status(
    db: Session, ctx: RequestContext, employee_id: uuid.UUID, status: EmployeeStatus
) -> Employee:
    emp = get_employee(db, ctx.tenant_id, employee_id)
    enforce(db, ctx, "identity.employee.manage", employee_target(emp), session_id=ctx.session_id)
    if emp.status != status:
        emp.status = status
        emp.status_changed_at = utcnow()
        revoked = 0
        if status == EmployeeStatus.INACTIVE:
            revoked = revoke_employee_sessions(
                db, emp.tenant_id, emp.id, SessionEndReason.EMPLOYEE_INACTIVE
            )
        audit.record(
            db,
            "employee.status_changed",
            str(status),
            tenant_id=emp.tenant_id,
            actor_employee_id=ctx.employee_id,
            subject_employee_id=emp.id,
            session_id=ctx.session_id,
            sessions_revoked=revoked,
        )
    db.commit()
    return emp
