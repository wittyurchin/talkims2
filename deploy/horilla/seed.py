"""TalkIMS demo data for Horilla: the company, weekly offs, leave types, the demo employees
(each a Horilla login: their employee code, password $HORILLA_PASSWORD) reporting to Priya,
their leave balances and some past requests. Runs inside Horilla, once (skips if seeded):

    python manage.py shell -c "exec(open('/seed.py').read())"

Same people as backend/src/talkims/identity/seed.py; leave as the old talkims.hr.PROFILES.
"""

import os
from datetime import date

from base.models import Company, CompanyLeaves, Holidays
from employee.models import Employee, EmployeeWorkInformation
from horilla_auth.models import HorillaUser
from leave.models import AvailableLeave, LeaveRequest, LeaveType

PASSWORD = os.environ.get("HORILLA_PASSWORD", "talkims-demo")
# code, first name, last name; Priya (HR admin) approves everyone's leave.
PEOPLE = [
    ("ACM-001", "Priya", "Nair"),
    ("ACM-002", "Ravi", "Kumar"),
    ("ACM-003", "Meera", "Iyer"),
    ("ACM-004", "Sanjay", "Patel"),
]
TYPES = {"Casual Leave": 12, "Sick Leave": 8, "Earned Leave": 18}
# per person, in order: {type: days used}, past requests (type, first, last, reason, status)
PROFILES = [
    ({"Casual Leave": 4, "Sick Leave": 1, "Earned Leave": 3}, [
        ("Casual Leave", "2026-11-20", "2026-11-20", "Family function in Satara", "approved"),
        ("Earned Leave", "2026-12-21", "2026-12-23", "Visiting parents in Nagpur", "requested"),
    ]),
    ({"Casual Leave": 3, "Sick Leave": 0, "Earned Leave": 6}, [
        ("Sick Leave", "2026-11-02", "2026-11-03", "Fever", "approved"),
        ("Casual Leave", "2026-12-04", "2026-12-04", "Bank work", "rejected"),
        ("Earned Leave", "2027-01-11", "2027-01-15", "Family vacation", "requested"),
    ]),
    ({"Casual Leave": 10, "Sick Leave": 2, "Earned Leave": 9}, [
        ("Casual Leave", "2026-12-17", "2026-12-18", "Sister's wedding", "approved"),
    ]),
    ({"Casual Leave": 11, "Sick Leave": 3, "Earned Leave": 7}, [
        ("Earned Leave", "2026-12-28", "2027-01-01", "Year-end trip to Kerala", "requested"),
    ]),
]  # fmt: skip
HOLIDAYS = [("Christmas", "2026-12-25"), ("Republic Day", "2027-01-26"), ("Holi", "2027-03-22")]


def seed() -> bool:
    if HorillaUser.objects.filter(username="acm-001").exists():
        return False
    company = Company.objects.create(company="Rachit Packaging", hq=True, city="Bhopal", country="India")
    for day in ("5", "6"):  # Saturday and Sunday off, every week
        CompanyLeaves.objects.create(based_on_week_day=day).company_id.add(company)
    for name, day in HOLIDAYS:
        Holidays.objects.create(name=name, start_date=day, end_date=day)
    types = {
        name: LeaveType.objects.create(
            name=name, payment="paid", total_days=days, limit_leave=True,
            require_approval="yes", require_attachment="no",
            exclude_company_leave="yes", exclude_holiday="yes", company_id=company,
        )  # fmt: skip
        for name, days in TYPES.items()
    }
    manager = None
    for (code, first, last), (used, past) in zip(PEOPLE, PROFILES, strict=True):
        make = HorillaUser.objects.create_superuser if manager is None else HorillaUser.objects.create_user
        user = make(username=code.lower(), email=f"{first.lower()}@acme.example", password=PASSWORD)
        e = Employee.objects.create(
            employee_user_id=user, badge_id=code, employee_first_name=first,
            employee_last_name=last, email=f"{first.lower()}@acme.example", phone="9800000000",
        )  # fmt: skip
        work, _ = EmployeeWorkInformation.objects.get_or_create(employee_id=e)
        work.company_id, work.reporting_manager_id = company, manager
        work.date_joining = date(2024, 4, 1)
        work.save()
        manager = manager or e
        for name, t in types.items():
            AvailableLeave.objects.create(employee_id=e, leave_type_id=t, available_days=0)
            AvailableLeave.objects.filter(employee_id=e, leave_type_id=t).update(
                available_days=TYPES[name] - used[name], total_leave_days=TYPES[name] - used[name]
            )
        for name, first_day, last_day, reason, status in past:
            r = LeaveRequest(
                employee_id=e, leave_type_id=types[name], description=reason,
                start_date=date.fromisoformat(first_day), end_date=date.fromisoformat(last_day),
            )  # fmt: skip
            r.save()
            LeaveRequest.objects.filter(pk=r.pk).update(status=status)
        AvailableLeave.objects.filter(employee_id=e).update()  # balances as set above
    return True


print("Horilla seeded." if seed() else "Horilla already seeded.")
