"""The HR specialist: leave balances, applying for leave, and the status of leave requests.

Every operation is an api call (/api/hr/leave/*); the business rules live there. The
employee is whoever the voice was recognised as (or the name they give): context for
the conversation, never authorisation.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import aiohttp
from livekit.agents import NOT_GIVEN, Agent, ToolError, function_tool

from talkims.agents.primary import VOICE_RULES, Call, PrimaryAgent, VoiceAgent
from talkims.platform.config import get_worker_settings

logger = logging.getLogger("talkims.hr")


async def call_api(method: str, path: str, **kwargs) -> dict | list:
    """The api's answer, or a ToolError the LLM can relay (e.g. "No employee matches…")."""
    url = f"{get_worker_settings().talkims_api_url}{path}"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as http:
            async with http.request(method, url, **kwargs) as r:
                body = await r.json(content_type=None)
                if r.status == 200:
                    return body
                logger.warning("api %s %s answered %s", method, path, r.status)
                detail = body.get("detail") if isinstance(body, dict) else None
                raise ToolError(detail if isinstance(detail, str) else "The request was invalid.")
    except (aiohttp.ClientError, TimeoutError, ValueError) as e:
        logger.warning("api unreachable at %s: %s", url, type(e).__name__)
        raise ToolError("The TalkIMS server is not reachable right now.") from e


HR_INSTRUCTIONS = f"""\
You are TalkIMS's HR specialist, now speaking with the employee about their leave.
{VOICE_RULES}
Use your tools for every balance, date and reference; never guess them.

Whose leave: always the employee you are speaking with. If voice recognition told you who \
they are, use that and don't ask. Otherwise ask their name once, and pass it to the tools \
as employee_name.

Leave types: Casual leave, Sick leave, Earned leave.

Leave balance: call leave_balance, then give the days left of the type they asked about, \
or of each type briefly if they asked in general. If some of those days are already in \
pending requests, mention it.

Applying for leave:
1. You need the leave type, the first and last day, and a short reason. Work out the \
dates from what they say and today's date: "Monday to Wednesday" means the coming Monday \
to Wednesday, and one day means the same first and last day. Ask for anything missing, \
one question at a time.
2. Before saving, say a one-sentence summary (type, first and last day with weekdays, \
reason) and ask the employee to confirm.
3. Only after they clearly say yes, call apply_for_leave. If they change something, \
summarise again and wait for a yes.
4. Then tell them the reference (like LR-2006), the number of working days, and that its \
status is Submitted.

Status of a request: call leave_requests with the reference if they give one, otherwise \
without it to get their latest requests, newest first. "My last request" is the first one.

Say dates as weekday, day and month, like "Monday 14 December".
If the employee asks about something other than leave, call back_to_assistant.
"""


class HRAgent(VoiceAgent):
    persona = "hr"

    def __init__(self, call: Call | None = None, chat_ctx=NOT_GIVEN) -> None:
        super().__init__(HR_INSTRUCTIONS, call, chat_ctx)

    async def on_enter(self) -> None:
        """Know today's date (for "next Monday"), then answer the request that brought us in."""
        today = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%A %d %B %Y")
        self._base_instructions = f"{HR_INSTRUCTIONS}\nToday is {today}."
        await self.update_instructions(f"{self._base_instructions}\n{self.call.note}")
        self.session.generate_reply()

    def _who(self, employee_name: str | None) -> dict:
        """The recognised employee, else the name they gave."""
        if employee_id := (self.call.speaker or {}).get("employee_id"):
            return {"employee_id": employee_id}
        if employee_name:
            return {"employee": employee_name}
        raise ToolError("You don't know who the employee is yet. Ask their name.")

    @function_tool
    async def leave_balance(self, employee_name: str | None = None) -> str:
        """The employee's leave balance per leave type.

        Args:
            employee_name: Only if voice recognition did not tell you who they are.
        """
        found = await call_api("GET", "/api/hr/leave/balances", params=self._who(employee_name))
        return json.dumps(found)

    @function_tool
    async def apply_for_leave(
        self,
        leave_type: str,
        first_day: str,
        last_day: str,
        reason: str,
        employee_name: str | None = None,
    ) -> str:
        """Submit a leave request. Only call this after the employee has confirmed your
        summary of it with a clear yes.

        Args:
            leave_type: Casual leave, Sick leave or Earned leave.
            first_day: First day of leave, as YYYY-MM-DD.
            last_day: Last day of leave, as YYYY-MM-DD (the same as first_day for one day).
            reason: The reason, in a few words.
            employee_name: Only if voice recognition did not tell you who they are.
        """
        body = self._who(employee_name) | {
            "leave_type": leave_type,
            "start_date": first_day,
            "end_date": last_day,
            "reason": reason,
            "room": self.call.room,
        }
        created = await call_api("POST", "/api/hr/leave/requests", json=body)
        logger.info("leave request %s submitted", created["reference"])
        return json.dumps(created, default=str)

    @function_tool
    async def leave_requests(
        self, reference: str | None = None, employee_name: str | None = None
    ) -> str:
        """A leave request by reference, or (no reference) the employee's latest requests,
        newest first.

        Args:
            reference: The request reference, e.g. "LR-2001".
            employee_name: Only if voice recognition did not tell you who they are.
        """
        params = {"reference": reference} if reference else self._who(employee_name)
        found = await call_api("GET", "/api/hr/leave/requests", params=params)
        return json.dumps(found, default=str) if found else "No matching leave request."

    @function_tool
    async def back_to_assistant(self) -> Agent:
        """Hand back to the general assistant for anything that is not about leave."""
        logger.info("handoff: hr -> primary")
        return PrimaryAgent(self.call, self.handoff_context())
