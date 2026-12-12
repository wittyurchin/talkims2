"""The HR specialist: leave balances, applying for leave, and the status of leave requests.

Leave lives in Horilla HR (talkims/horilla.py). Reads go through horilla-mcp: the LLM calls
three of its tools directly, each run as the employee speaking (recognised by voice, or by
name and PIN). Applying for leave is a write, so it needs the employee's PIN, checked in
code (confirm_pin, then apply_for_leave), never by the LLM.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from difflib import SequenceMatcher
from zoneinfo import ZoneInfo

import aiohttp
from livekit.agents import NOT_GIVEN, Agent, ToolError, function_tool, mcp

from talkims.agents.primary import VOICE_RULES, Call, PrimaryAgent, VoiceAgent
from talkims.horilla import HorillaMCP
from talkims.platform.config import get_worker_settings

logger = logging.getLogger("talkims.hr")


async def call_api(method: str, path: str, **kwargs) -> dict | list:
    """The api's answer, or a ToolError the LLM can relay (e.g. "Wrong PIN.")."""
    url = f"{get_worker_settings().talkims_api_url}{path}"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as http:
            async with http.request(method, url, **kwargs) as r:
                body = await r.json(content_type=None)
                if r.status == 200:
                    return body
                logger.warning("api %s %s answered %s", method, path, r.status)
                detail = body.get("detail") if isinstance(body, dict) else None
                if isinstance(detail, dict):  # identity errors: {code, message, ...}
                    left = detail.get("attempts_left")
                    more = f" {left} attempts left." if left is not None else ""
                    raise ToolError(f"{detail.get('message', 'Refused.')}{more}")
                raise ToolError(detail if isinstance(detail, str) else "The request was invalid.")
    except (aiohttp.ClientError, TimeoutError, ValueError) as e:
        logger.warning("api unreachable at %s: %s", url, type(e).__name__)
        raise ToolError("The TalkIMS server is not reachable right now.") from e


# The horilla-mcp tools the LLM calls, and the fields of each row it needs to answer.
KEEP = {
    "get_my_leave_balance": ("leave_type_id", "available_days"),
    "list_my_leave_requests": (
        "id", "leave_type_id", "start_date", "end_date", "requested_days", "status",
    ),
    "list_holidays": ("name", "start_date", "end_date"),
}  # fmt: skip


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
You are TalkIMS's HR specialist, now speaking with the employee about their leave.
{VOICE_RULES}
Use your tools for every balance, date and request; never guess them.

Whose leave: always the employee you are speaking with; the tools answer for them. If a \
tool says you don't know who they are, ask their name and their 6-digit PIN, and call \
confirm_pin with both.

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
If the employee asks about something other than leave, call back_to_assistant.
"""


class HRAgent(VoiceAgent):
    persona = "hr"

    def __init__(self, call: Call | None = None, chat_ctx=NOT_GIVEN) -> None:
        self._horilla = HorillaMCP(self._who, allowed_tools=list(KEEP), tool_result_resolver=brief)
        tools = [mcp.MCPToolset(id="horilla", mcp_server=self._horilla)]
        super().__init__(HR_INSTRUCTIONS, call, chat_ctx, tools=tools)

    def _employee(self) -> dict | None:
        """Who HR is speaking with: their PIN if they gave it (and are still speaking),
        else their recognised voice. {employee_id, code, name}"""
        speaker, pin = self.call.speaker, self.call.pin_ok
        if pin and (speaker is None or str(speaker["employee_id"]) == pin["employee_id"]):
            return pin
        if speaker and speaker.get("code"):
            return {"employee_id": str(speaker["employee_id"]), "code": speaker["code"]}
        return None

    def _who(self) -> str | None:
        return (self._employee() or {}).get("code")

    async def on_enter(self) -> None:
        """Know today's date (for "next Monday"), then answer the request that brought us in."""
        today = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%A %d %B %Y")
        self._base_instructions += f"\nToday is {today}."
        await self.update_instructions(f"{self._base_instructions}\n{self.call.note}")
        self.session.generate_reply()

    @function_tool
    async def confirm_pin(self, pin: str, employee_name: str | None = None) -> str:
        """Check the employee's 6-digit PIN. Needed before applying for leave, and to know
        who they are when their voice was not recognised.

        Args:
            pin: The 6 digits they said.
            employee_name: Their name, only if you don't know who they are.
        """
        staff = await call_api("GET", "/api/identity/employees")
        if employee_name:
            said = employee_name.lower().strip()
            score = lambda e: max(  # noqa: E731  "Ravi", "ravi kumar", "Ravee"
                SequenceMatcher(None, said, n).ratio()
                for n in [e["name"].lower(), *e["name"].lower().split()]
            )
            best = sorted(staff, key=score, reverse=True)
            if not best or score(best[0]) < 0.7:
                raise ToolError(f"No employee is called '{employee_name}'. Ask their full name.")
            person = best[0]
        elif (who := self._employee()) is not None:
            person = next(e for e in staff if str(e["id"]) == who["employee_id"])
        else:
            raise ToolError("You don't know who they are: ask their name too.")
        digits = "".join(c for c in pin if c.isdigit())
        device = f"talkims-voice-{self.call.room or 'call'}"
        login = {"employee_id": str(person["id"]), "pin": digits, "device_id": device}
        await call_api("POST", "/api/identity/login", json=login)  # ToolError if wrong
        self.call.pin_ok = {
            "employee_id": str(person["id"]),
            "code": person["code"],
            "name": person["name"],
        }
        logger.info("PIN confirmed for %s", person["code"])
        return f"PIN confirmed: you are speaking with {person['name']}."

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
        who, pin = self._employee(), self.call.pin_ok
        if who is None or pin is None or pin["employee_id"] != who["employee_id"]:
            raise ToolError("Ask for their 6-digit PIN and call confirm_pin first.")
        types = await self._horilla.call("list_leave_types", {})
        wanted = leave_type.lower().replace("leave", "").strip()
        found = [t for t in types if wanted and wanted in t["name"].lower()]
        if len(found) != 1:
            raise ToolError(f"Leave types are: {', '.join(t['name'] for t in types)}.")
        args = {"leave_type_id": found[0]["id"], "start_date": first_day, "end_date": last_day}
        created = await self._horilla.call("apply_leave", args | {"description": reason})
        logger.info("leave request %s applied for %s", created.get("id"), who["code"])
        return json.dumps({k: created.get(k) for k in ("id", "requested_days", "status")})

    @function_tool
    async def back_to_assistant(self) -> Agent:
        """Hand back to the general assistant for anything that is not about leave."""
        logger.info("handoff: hr -> primary")
        return PrimaryAgent(self.call, self.handoff_context())
