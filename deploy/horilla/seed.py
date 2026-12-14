"""TalkIMS demo data for Horilla: the company, weekly offs, leave types, the demo employees
(each a Horilla login: their employee code, password $HORILLA_PASSWORD) reporting to Priya,
their leave balances and some past requests (once: skipped if seeded). Then, on every run:
each person's shift and machine, the past week's attendance, and what every employee may
read (holidays, shift times). Runs inside Horilla:

    python manage.py shell -c "exec(open('/seed.py').read())"

Same people as backend/src/talkims/identity/seed.py; leave as the old talkims.hr.PROFILES.
"""

import os
import random
from datetime import date, datetime, time, timedelta

from django.contrib.auth.models import Permission

from attendance.models import Attendance
from base.models import Company, CompanyLeaves, EmployeeShift, EmployeeShiftDay, EmployeeShiftSchedule, Holidays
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
# Shifts, Monday to Friday (same as accounts.py, which gives new floor staff a plant shift).
SHIFTS = {
    "Morning Shift": ("06:00", "14:00"),
    "Afternoon Shift": ("14:00", "22:00"),
    "General Shift": ("09:30", "18:30"),  # the office
}
# code: shift, and the machine they run (Horilla's work location field; office staff: their desk).
FLOOR = {
    "ACM-001": ("General Shift", "HR desk, Bhopal Office"),
    "ACM-002": ("Afternoon Shift", "Printing Line 1, the Heidelberg Speedmaster offset press"),
    "ACM-003": ("Morning Shift", "Die-Cutting Line, the Bobst die-cutter"),
    "ACM-004": ("General Shift", "Accounts desk, Bhopal Office"),
}
# What every employee may read through Horilla's API (company holidays, their shift's times).
EMPLOYEE_PERMISSIONS = ("view_holidays", "view_employeeshiftschedule")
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


def shift(name: str) -> EmployeeShift:
    s, made = EmployeeShift.objects.get_or_create(employee_shift=name)
    if made:
        start, end = SHIFTS[name]
        for d in ("monday", "tuesday", "wednesday", "thursday", "friday"):
            day, _ = EmployeeShiftDay.objects.get_or_create(day=d)
            EmployeeShiftSchedule.objects.create(
                day=day, shift_id=s, start_time=start, end_time=end, minimum_working_hour="08:00"
            )
    return s


def floor() -> None:
    """Shifts, machines, read permissions, and attendance for the last 7 days (missing days
    only), so "my shift", "my machine" and "my attendance this week" have answers."""
    perms = Permission.objects.filter(codename__in=EMPLOYEE_PERMISSIONS)
    for user in HorillaUser.objects.filter(employee_get__isnull=False):
        user.user_permissions.add(*perms)
    for code, (name, machine) in FLOOR.items():
        e = Employee.objects.filter(badge_id=code).first()
        if e is None:
            continue
        work = e.employee_work_info
        work.shift_id, work.location = shift(name), machine
        work.save()
        start, end = (time.fromisoformat(t) for t in SHIFTS[name])
        today = date.today()
        for back in range(1, 8):
            d = today - timedelta(days=back)
            if d.weekday() >= 5 or Attendance.objects.filter(employee_id=e, attendance_date=d).exists():
                continue
            late = random.choice((-10, -5, -2, 0, 3, 12))  # minutes after the shift starts
            day_in = (datetime.combine(d, start) + timedelta(minutes=late)).time()
            Attendance(
                employee_id=e, shift_id=work.shift_id, attendance_date=d,
                attendance_clock_in_date=d, attendance_clock_in=day_in,
                attendance_clock_out_date=d, attendance_clock_out=end,
                attendance_worked_hour=_hours(datetime.combine(d, end) - datetime.combine(d, day_in)),
                minimum_hour="08:00", attendance_validated=True,
            ).save()  # fmt: skip


def _hours(t: timedelta) -> str:
    minutes = int(t.total_seconds()) // 60
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


print("Horilla seeded." if seed() else "Horilla already seeded.")
floor()
print("Shifts, machines, permissions and attendance up to date.")
