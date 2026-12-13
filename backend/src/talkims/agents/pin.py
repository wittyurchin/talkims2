"""The PIN check before a write: applying for leave (HR), or raising a material request
or reporting production (inventory). Voice recognition says who is speaking; a write
needs the employee's PIN too, said or typed, checked by the api's identity service (never by
the LLM). product.md.
"""

from __future__ import annotations

import logging
from difflib import SequenceMatcher

import aiohttp
from livekit.agents import ToolError, function_tool

from talkims.platform.config import get_worker_settings

logger = logging.getLogger("talkims.pin")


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


class PinCheck:
    """For a colleague that writes: the confirm_pin tool, and who has proved it."""

    def _employee(self) -> dict | None:
        """Who we are speaking with: their PIN if they gave it (and are still speaking),
        else their recognised voice. {employee_id, code, name}"""
        speaker, pin = self.call.speaker, self.call.pin_ok
        if pin and (speaker is None or str(speaker["employee_id"]) == pin["employee_id"]):
            return pin
        if speaker and speaker.get("code"):
            return {"employee_id": str(speaker["employee_id"]), "code": speaker["code"]}
        return None

    def _pinned(self) -> dict:
        """The employee who gave their PIN in this call and is still the one speaking."""
        who, pin = self._employee(), self.call.pin_ok
        if who is None or pin is None or pin["employee_id"] != who["employee_id"]:
            raise ToolError("Ask for their 6-digit PIN and call confirm_pin first.")
        return pin

    @function_tool
    async def confirm_pin(self, pin: str, employee_name: str | None = None) -> str:
        """Check the employee's 6-digit PIN. Needed before a write (applying for leave, raising a
        material request, reporting production), and to know who they are when their voice
        was not recognised.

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
