"""HR: leave balances, applying for leave, and the status of leave requests.

The agent worker calls these endpoints; it never touches the database. The employee is
the recognised caller (or the name they gave), which is context, not verification: a
request is only ever "Submitted", for a person to approve.
"""

import re
import uuid
from datetime import date
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from talkims.hr import LEAVE_TYPES, find_employee, find_leave_type, working_days
from talkims.models.hr import LeaveBalance, LeaveRequest
from talkims.platform.database import get_db

router = APIRouter(prefix="/api/hr/leave", tags=["hr"])
INDIA = ZoneInfo("Asia/Kolkata")  # the employees' dates


@router.get("/balances")
def balances(
    employee_id: uuid.UUID | None = None,
    employee: str | None = None,
    db: Session = Depends(get_db),
) -> dict:
    """Days left per leave type, and days already asked for in Submitted requests."""
    e = find_employee(db, employee_id, employee)
    pending = dict(
        db.execute(
            select(LeaveRequest.leave_type, func.sum(LeaveRequest.days))
            .where(LeaveRequest.employee_id == e.id, LeaveRequest.status == "Submitted")
            .group_by(LeaveRequest.leave_type)
        ).all()
    )
    rows = db.scalars(select(LeaveBalance).where(LeaveBalance.employee_id == e.id))
    by_type = {b.leave_type: b for b in rows}
    return {
        "employee": e.name,
        "balances": [
            {
                "leave_type": t,
                "days_left": by_type[t].total - by_type[t].used,
                "days_per_year": by_type[t].total,
                "days_in_pending_requests": pending.get(t, 0),
            }
            for t in LEAVE_TYPES
            if t in by_type
        ],
    }


class LeaveIn(BaseModel):
    leave_type: str = Field(min_length=1)
    start_date: date
    end_date: date
    reason: str = Field(min_length=1, max_length=500)
    employee_id: uuid.UUID | None = None
    employee: str | None = None
    room: str | None = Field(default=None, max_length=128)


def _out(r: LeaveRequest) -> dict:
    return {
        "reference": f"LR-{r.number}",
        "employee": r.employee.name,
        "leave_type": r.leave_type,
        "first_day": r.start_date.strftime("%A %d %B %Y"),
        "last_day": r.end_date.strftime("%A %d %B %Y"),
        "working_days": r.days,
        "reason": r.reason,
        "status": r.status,
        "applied_on": r.created_at.astimezone(INDIA).date(),
    }


@router.post("/requests")
def apply(body: LeaveIn, db: Session = Depends(get_db)) -> dict:
    e = find_employee(db, body.employee_id, body.employee)
    kind = find_leave_type(body.leave_type)
    if body.end_date < body.start_date:
        raise HTTPException(422, "The last day is before the first day.")
    days = working_days(body.start_date, body.end_date)
    if days == 0:
        raise HTTPException(422, "Those dates are all on a weekend; no leave is needed.")
    balance = db.get(LeaveBalance, (e.id, kind))
    left = balance.total - balance.used if balance else 0
    if days > left:
        short = f"That is {days} working days; {kind.lower()} has only {left:g} left."
        raise HTTPException(409, short)
    r = LeaveRequest(
        tenant_id=e.tenant_id,
        employee_id=e.id,
        leave_type=kind,
        start_date=body.start_date,
        end_date=body.end_date,
        days=days,
        reason=body.reason,
        room=body.room,
    )
    db.add(r)
    db.commit()
    return _out(r)


@router.get("/requests")
def find_requests(
    reference: str | None = None,
    employee_id: uuid.UUID | None = None,
    employee: str | None = None,
    db: Session = Depends(get_db),
) -> list[dict]:
    """One request by reference ('LR-2001', 'lr 2001', '2001'), else the employee's
    latest few, newest first."""
    query = select(LeaveRequest).order_by(LeaveRequest.number.desc()).limit(5)
    if reference:
        digits = re.sub(r"\D", "", reference)
        if not digits:
            raise HTTPException(422, "A reference looks like LR-2001.")
        query = query.where(LeaveRequest.number == int(digits))
    else:
        query = query.where(LeaveRequest.employee_id == find_employee(db, employee_id, employee).id)
    return [_out(r) for r in db.scalars(query)]
