"""The HR specialist: the employee's shift and machine, attendance (clocking in and out),
leave balances, applying for leave, the status of leave requests, and holidays.

All of it lives in Horilla HR (talkims/horilla.py). The LLM calls horilla-mcp's tools
directly, each run as the employee speaking (recognised by voice, or by name and PIN).
Clocking in or out needs only the voice: it is the speaker's own attendance, and Horilla
keeps the time. Applying for leave needs the employee's PIN, checked in code (confirm_pin,
then apply_for_leave), never by the LLM. The shift's times and the machine (Horilla's work
location) come from Horilla's REST API, which horilla-mcp doesn't cover.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from livekit.agents import NOT_GIVEN, ToolError, function_tool, mcp

from talkims.agents.pin import PinCheck
from talkims.agents.primary import VOICE_RULES, Call, VoiceAgent
from talkims.horilla import HorillaMCP, rest, sign_in

logger = logging.getLogger("talkims.hr")


# The horilla-mcp tools the LLM calls, and the fields of each row it needs to answer.
KEEP = {
    "get_my_leave_balance": ("leave_type_id", "available_days"),
    "list_my_leave_requests": (
        "id", "leave_type_id", "start_date", "end_date", "requested_days", "status",
    ),
    "list_holidays": ("name", "start_date", "end_date"),
    "list_my_attendance": (
        "attendance_date", "attendance_clock_in", "attendance_clock_out",
        "attendance_worked_hour", "shift_name",
    ),
}  # fmt: skip
MCP_TOOLS = [*KEEP, "clock_in", "clock_out"]  # these two answer a short message


def brief(ctx: mcp.MCPToolResultContext) -> str:
    """A tool's result with only the fields kept (leave types as their name)."""
    data = json.loads(ctx.result.content[0].text)
    rows = data.get("results", data) if isinstance(data, dict) else data
    keep = KEEP.get(ctx.tool_name)
    if keep is None or not isinstance(rows, list):
        return json.dumps(data)
    named = lambda v: v.get("name") if isinstance(v, dict) else v  # noqa: E731
    return json.dumps([{k: named(row.get(k)) for k in keep} for row in rows])


HR_INSTRUCTIONS = f"""\
You are TalkIMS's HR specialist, now speaking with the employee about their shift, \
attendance or leave.
{VOICE_RULES}
Use your tools for every shift, time, balance, date and request; never guess them.

Whose leave: always the employee you are speaking with; the tools answer for them. If a \
tool says you don't know who they are, ask their name and their 6-digit PIN, and call \
confirm_pin with both.

Shift and machine: call my_shift_and_machine. Give the shift's name and times (like "2 pm \
to 10 pm"), and the machine or desk they are assigned to.

Attendance: when they say they have come in, or ask to mark attendance, call clock_in; \
when they are leaving, clock_out. No confirmation or PIN is needed. Then say it is done \
and the time now. Asked about their attendance (this week, last week, a day), call \
list_my_attendance (newest first) and answer briefly: the days, when they came in and \
left, and hours worked. Coming in after their shift starts is late.

Holidays: call list_holidays; mention the ones from today on.

Leave types: Casual Leave, Sick Leave, Earned Leave.

Leave balance: call get_my_leave_balance, then give the days left of the type they asked \
about, or of each type briefly if they asked in general. Days in requests still waiting \
for approval are not taken off yet: if list_my_leave_requests shows some, mention them.

Applying for leave:
1. You need the leave type, the first and last day, and a short reason. Work out the \
dates from what they say and today's date: "Monday to Wednesday" means the coming Monday \
to Wednesday, and one day means the same first and last day. Ask for anything missing, \
one question at a time.
2. Before applying, say a one-sentence summary (type, first and last day with weekdays, \
reason) and ask the employee to confirm.
3. After they clearly say yes, ask for their 6-digit PIN (unless they already gave it in \
this call) and call confirm_pin. If it is wrong, say so and ask again.
4. Then call apply_for_leave. If they change something, summarise again and wait for a yes.
5. Tell them the request number, the number of days, and that it is waiting for their \
manager's approval.

Status of a request: call list_my_leave_requests; it lists their requests, newest first. \
"My last request" is the first one. Statuses: requested means waiting for approval.

Say dates as weekday, day and month, like "Monday 14 December". Never read out a PIN.
"""


class HRAgent(PinCheck, VoiceAgent):
    capability = "hr"

    def __init__(self, call: Call | None = None, chat_ctx=NOT_GIVEN, note: str = "") -> None:
        self._horilla = HorillaMCP(self._who, allowed_tools=MCP_TOOLS, tool_result_resolver=brief)
        tools = [mcp.MCPToolset(id="horilla", mcp_server=self._horilla)]
        super().__init__(HR_INSTRUCTIONS, call, chat_ctx, note, tools=tools)

    def _who(self) -> str | None:
        return (self._employee() or {}).get("code")

    async def on_enter(self) -> None:
        """Know today's date (for "next Monday"), then answer the request that brought us in."""
        now = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%A %d %B %Y, %I:%M %p")
        self._base_instructions += f"\nNow it is {now}."
        await self.update_instructions(f"{self._base_instructions}\n{self.call.note}")
        await super().on_enter()

    @function_tool
    async def my_shift_and_machine(self) -> str:
        """The employee's shift (name, start and end time; Monday to Friday) and the
        machine or desk they are assigned to, from Horilla."""
        code = self._who()
        if code is None:
            raise ToolError("You don't know who you are speaking with: ask their name and PIN.")
        _, me = await sign_in(code)
        work = await rest(code, "GET", "/api/employee/employee-work-information/")
        [mine] = [w for w in work["results"] if w["employee_id"] == me["id"]] or [{}]
        if not mine.get("shift_id"):
            return json.dumps({"shift": None, "machine": mine.get("location")})
        times = [s for s in await rest(code, "GET", "/api/base/employee-shift-schedules/")
                 if s["shift_id"] == mine["shift_id"]]  # fmt: skip
        return json.dumps({
            "shift": mine["shift_name"],
            "start": times[0]["start_time"] if times else None,
            "end": times[0]["end_time"] if times else None,
            "machine": mine.get("location"),
        })  # fmt: skip

    @function_tool
    async def apply_for_leave(
        self, leave_type: str, first_day: str, last_day: str, reason: str
    ) -> str:
        """Apply for leave in Horilla. Only after the employee confirmed your summary with a
        clear yes, and confirm_pin succeeded in this call.

        Args:
            leave_type: Casual Leave, Sick Leave or Earned Leave.
            first_day: First day of leave, as YYYY-MM-DD.
            last_day: Last day of leave, as YYYY-MM-DD (the same as first_day for one day).
            reason: The reason, in a few words.
        """
        who = self._pinned()
        types = await self._horilla.call("list_leave_types", {})
        wanted = leave_type.lower().replace("leave", "").strip()
        found = [t for t in types if wanted and wanted in t["name"].lower()]
        if len(found) != 1:
            raise ToolError(f"Leave types are: {', '.join(t['name'] for t in types)}.")
        args = {"leave_type_id": found[0]["id"], "start_date": first_day, "end_date": last_day}
        created = await self._horilla.call("apply_leave", args | {"description": reason})
        logger.info("leave request %s applied for %s", created.get("id"), who["code"])
        return json.dumps({k: created.get(k) for k in ("id", "requested_days", "status")})
