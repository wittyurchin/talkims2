"""Employee accounts in Horilla for TalkIMS's onboarding (the People tab).

Horilla's REST API cannot create employees (that route is switched off in 2.5) or set
another user's password, so this small HTTP service runs inside the Horilla image and
does it with Horilla's own models, the same way seed.py does:

    GET    /employees          -> {"codes": ["ACM-001", ...]}   (active logins)
    PUT    /employees/ACM-006  {"name": "Asha Verma"} -> creates or re-activates
    DELETE /employees/ACM-006  -> deactivates the login

Each employee is a login named after their code (acm-006), password $HORILLA_PASSWORD,
reporting to the first employee (Priya), with the full yearly leave of every leave type
and one of the plant's two shifts: the one with fewer people (at random when even).
Every request needs "Authorization: Bearer $HORILLA_MCP_TOKEN".
"""

import json
import os
import random
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from django.contrib.auth.models import Permission
from django.db import close_old_connections, transaction
from base.models import EmployeeShift, EmployeeShiftDay, EmployeeShiftSchedule
from employee.models import Employee, EmployeeWorkInformation
from horilla_auth.models import HorillaUser
from leave.models import AvailableLeave, LeaveType

PASSWORD = os.environ.get("HORILLA_PASSWORD", "talkims-demo")
TOKEN = os.environ["HORILLA_MCP_TOKEN"]
# The plant's shifts, Monday to Friday (Saturday and Sunday are company leave, seed.py).
SHIFTS = {"Morning Shift": ("06:00", "14:00"), "Afternoon Shift": ("14:00", "22:00")}
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday")


def shift(name: str) -> EmployeeShift:
    s, made = EmployeeShift.objects.get_or_create(employee_shift=name)
    if made:
        start, end = SHIFTS[name]
        for d in WEEKDAYS:
            day, _ = EmployeeShiftDay.objects.get_or_create(day=d)
            EmployeeShiftSchedule.objects.create(
                day=day, shift_id=s, start_time=start, end_time=end, minimum_working_hour="08:00"
            )
    return s


@transaction.atomic
def ensure(code: str, name: str) -> None:
    first, _, last = name.strip().partition(" ")
    user = HorillaUser.objects.filter(username=code.lower()).first()
    if user is None:
        user = HorillaUser.objects.create_user(
            username=code.lower(), email=f"{code.lower()}@acme.example", password=PASSWORD
        )
    user.is_active = True
    user.save()
    # What every employee may read: company holidays, their shift's times (as seed.py).
    user.user_permissions.add(
        *Permission.objects.filter(codename__in=("view_holidays", "view_employeeshiftschedule"))
    )
    e = Employee.objects.filter(employee_user_id=user).first()
    if e is None:
        e = Employee.objects.create(
            employee_user_id=user, badge_id=code, employee_first_name=first,
            employee_last_name=last or "-", email=f"{code.lower()}@acme.example",
            phone="9800000000",
        )  # fmt: skip
    manager = Employee.objects.filter(badge_id="ACM-001").first()
    work, _ = EmployeeWorkInformation.objects.get_or_create(employee_id=e)
    work.company_id = manager.employee_work_info.company_id if manager else None
    work.reporting_manager_id = manager if manager != e else None
    work.date_joining = work.date_joining or date.today()
    if work.shift_id is None:
        count = lambda n: EmployeeWorkInformation.objects.filter(shift_id__employee_shift=n).count()  # noqa: E731
        work.shift_id = shift(min(SHIFTS, key=lambda n: (count(n), random.random())))
    work.save()
    for t in LeaveType.objects.all():
        if not AvailableLeave.objects.filter(employee_id=e, leave_type_id=t).exists():
            AvailableLeave.objects.create(employee_id=e, leave_type_id=t, available_days=0)
            AvailableLeave.objects.filter(employee_id=e, leave_type_id=t).update(
                available_days=t.total_days, total_leave_days=t.total_days
            )


class Handler(BaseHTTPRequestHandler):
    def _reply(self, status: int, body: dict | None = None) -> None:
        data = json.dumps(body or {}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _handle(self, method: str) -> None:
        close_old_connections()
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            return self._reply(401, {"error": "unauthorised"})
        parts = self.path.strip("/").split("/")
        try:
            if method == "GET" and parts == ["employees"]:
                users = HorillaUser.objects.filter(is_active=True, employee_get__isnull=False)
                return self._reply(200, {"codes": [u.username.upper() for u in users]})
            if len(parts) == 2 and parts[0] == "employees":
                code = parts[1].upper()
                if method == "PUT":
                    length = int(self.headers.get("Content-Length") or 0)
                    ensure(code, json.loads(self.rfile.read(length) or b"{}")["name"])
                    return self._reply(200, {"code": code})
                if method == "DELETE":
                    HorillaUser.objects.filter(username=code.lower()).update(is_active=False)
                    return self._reply(200, {"code": code})
            return self._reply(404, {"error": "not found"})
        except Exception as e:  # reported to TalkIMS, which shows it on the People tab
            return self._reply(500, {"error": str(e)})

    def do_GET(self):  # noqa: N802
        self._handle("GET")

    def do_PUT(self):  # noqa: N802
        self._handle("PUT")

    def do_DELETE(self):  # noqa: N802
        self._handle("DELETE")


print("Horilla accounts service on :9000", flush=True)
ThreadingHTTPServer(("", 9000), Handler).serve_forever()
