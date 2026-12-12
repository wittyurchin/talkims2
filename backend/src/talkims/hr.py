"""HR: leave types, finding the employee, counting leave days, and the demo leave data.

Demo data only (see PROFILES). HTTP: routes/hr.py.
"""

import re
import uuid
from datetime import date, timedelta
from difflib import SequenceMatcher

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from talkims.models.hr import LeaveBalance, LeaveRequest
from talkims.models.identity import Employee, Organisation


def _words(text: str) -> set[str]:
    return {w.removesuffix("s") for w in re.findall(r"[^\W_]+", text.lower()) if len(w) > 1}


def _matches(query: str, items: list, text) -> list:
    """Items whose words include every word of the query ('pastry box' -> both pastry boxes)."""
    q = _words(query)
    if exact := [i for i in items if text(i).lower() == query.strip().lower()]:
        return exact
    return [i for i in items if q and q <= _words(text(i))]


# leave type -> other words people use for it
LEAVE_TYPES = {
    "Casual leave": "cl personal",
    "Sick leave": "sl medical",
    "Earned leave": "el pl privilege annual vacation",
}


def find_leave_type(name: str) -> str:
    q = _words(name) - {"leave", "leaf"}
    found = [t for t, other in LEAVE_TYPES.items() if q & _words(f"{t} {other}")]
    if len(found) != 1:
        raise HTTPException(404, f"Leave types are: {', '.join(LEAVE_TYPES)}.")
    return found[0]


def find_employee(db: Session, employee_id: uuid.UUID | None, name: str | None) -> Employee:
    """The recognised employee, or the one the caller named. Context, not verification."""
    if employee_id:
        if e := db.get(Employee, employee_id):
            return e
        raise HTTPException(404, "Unknown employee.")
    if not name:
        raise HTTPException(422, "Ask the employee for their name.")
    staff = list(db.scalars(select(Employee).where(Employee.active)))
    found = _matches(name, staff, lambda e: e.name)
    if not found:  # speech-to-text spelling, e.g. "Debya" for Dibya
        found = [e for e in staff if _sounds_like(name, e.name)]
    if len(found) != 1:
        raise HTTPException(404, f"No single employee is called '{name}'. Ask their full name.")
    return found[0]


def _sounds_like(said: str, name: str) -> bool:
    said, name = said.lower().strip(), name.lower()
    return any(SequenceMatcher(None, said, n).ratio() >= 0.7 for n in [name, *name.split()])


def working_days(start: date, end: date) -> int:
    """Monday to Friday, both ends included. No holidays or policies."""
    return sum((start + timedelta(d)).weekday() < 5 for d in range((end - start).days + 1))


# --- demo data -----------------------------------------------------------------------

# Leave profiles, handed to active employees in code order (cycling), so people added in
# the Voices tab get leave data too: {type: (days for the year, used)}, and past requests
# oldest first (type, first day, last day, reason, status).
PROFILES = [
    ({"Casual leave": (12, 4), "Sick leave": (8, 1), "Earned leave": (18, 3)}, [
        ("Casual leave", "2026-11-20", "2026-11-20", "Family function in Satara", "Approved"),
        ("Earned leave", "2026-12-21", "2026-12-23", "Visiting parents in Nagpur", "Submitted"),
    ]),
    ({"Casual leave": (12, 3), "Sick leave": (8, 0), "Earned leave": (18, 6)}, [
        ("Sick leave", "2026-11-02", "2026-11-03", "Fever", "Approved"),
        ("Casual leave", "2026-12-04", "2026-12-04", "Bank work", "Rejected"),
        ("Earned leave", "2027-01-11", "2027-01-15", "Family vacation", "Submitted"),
    ]),
    ({"Casual leave": (12, 10), "Sick leave": (8, 2), "Earned leave": (18, 9)}, [
        ("Casual leave", "2026-12-17", "2026-12-18", "Sister's wedding", "Approved"),
    ]),
    ({"Casual leave": (12, 11), "Sick leave": (8, 3), "Earned leave": (18, 7)}, [
        ("Earned leave", "2026-12-28", "2027-01-01", "Year-end trip to Kerala", "Submitted"),
    ]),
]  # fmt: skip


def seed_hr(db: Session) -> bool:
    """Give every active employee without leave data a profile. Safe to re-run."""
    org = db.scalar(select(Organisation))
    if org is None:
        return False
    staff = db.scalars(select(Employee).where(Employee.active).order_by(Employee.code)).all()
    done = set(db.scalars(select(LeaveBalance.employee_id)))
    for i, e in enumerate(staff):
        if e.id in done:
            continue
        balances, requests = PROFILES[i % len(PROFILES)]
        for kind, (total, used) in balances.items():
            db.add(LeaveBalance(employee_id=e.id, leave_type=kind, total=total, used=used))
        for kind, first, last, reason, status in requests:
            start, end = date.fromisoformat(first), date.fromisoformat(last)
            db.add(
                LeaveRequest(
                    tenant_id=org.id,
                    employee_id=e.id,
                    leave_type=kind,
                    start_date=start,
                    end_date=end,
                    days=working_days(start, end),
                    reason=reason,
                    status=status,
                )
            )
            db.flush()  # numbered oldest first
    db.commit()
    return len(done) < len(staff)
