"""The inventory specialist: stock at a site, and raising or following up material requests.

Every operation is an api call (/api/inventory/*); the business rules live there. The
recognised caller and their site are context for the conversation, never authorisation.
"""

from __future__ import annotations

import json
import logging

import aiohttp
from livekit.agents import NOT_GIVEN, Agent, ToolError, function_tool

from talkims.agents.primary import VOICE_RULES, Call, PrimaryAgent, VoiceAgent
from talkims.platform.config import get_worker_settings

logger = logging.getLogger("talkims.inventory")

INVENTORY_INSTRUCTIONS = f"""\
You are TalkIMS's inventory specialist, now speaking with the employee.
{VOICE_RULES}
Say quantities with their unit.

Use your tools for every number; never guess stock or invent a request reference.

Checking stock: use the employee's own site when they don't name one. If you don't know \
their site and they didn't name one, check all sites. If the tool returns several items \
(for example two sizes of steel bar), give each briefly or ask which one they mean. If \
an item is running low (below its minimum), say so.

Raising a material request:
1. You need the item, the quantity and the site. "My site" means the employee's own site; \
if you don't know it, ask. Ask for anything missing, one question at a time.
2. Before creating it, say a one-sentence summary (quantity, unit, item, site) and ask the \
employee to confirm.
3. Only after they clearly say yes, call raise_material_request. If they change \
something, summarise again and wait for a yes.
4. Then tell them the reference (like MR-1001) and that its status is Submitted.

Status of a request: call request_status with the reference if they give one, otherwise \
without it to find their latest requests.

If the employee asks about something other than inventory, call back_to_assistant.
"""


async def call_api(method: str, path: str, **kwargs) -> dict | list:
    """The api's answer, or a ToolError the LLM can relay (e.g. "No item matches…")."""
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
        raise ToolError("The inventory system is not reachable right now.") from e


class InventoryAgent(VoiceAgent):
    def __init__(self, call: Call | None = None, chat_ctx=NOT_GIVEN) -> None:
        super().__init__(INVENTORY_INSTRUCTIONS, call, chat_ctx)

    async def on_enter(self) -> None:
        """Learn the items and sites, then answer the request that brought us in."""
        try:
            catalogue = await call_api("GET", "/api/inventory")
        except ToolError:
            catalogue = {"items": [], "sites": []}  # the tools will say what's wrong
        items = "; ".join(f"{i['name']} (in {i['unit']})" for i in catalogue["items"])
        site = (self.call.speaker or {}).get("site")
        known = (
            f"The employee's own site is {site}." if site else "You don't know the employee's site."
        )
        self._base_instructions = (
            f"{INVENTORY_INSTRUCTIONS}\nItems: {items}.\n"
            f"Sites: {', '.join(catalogue['sites'])}.\n{known}"
        )
        await self.update_instructions(f"{self._base_instructions}\n{self.call.note}")
        self.session.generate_reply()

    @function_tool
    async def check_stock(self, item: str, site: str | None = None) -> str:
        """Current stock of an item, at one site or (site omitted) at every site.

        Args:
            item: The item as named in the item list, e.g. "Cement OPC 53 grade" or "steel".
            site: A site name from the site list; omit to check every site.
        """
        params = {"item": item} | ({"site": site} if site else {})
        return json.dumps(await call_api("GET", "/api/inventory/stock", params=params))

    @function_tool
    async def raise_material_request(self, item: str, quantity: float, site: str) -> str:
        """Create a material request. Only call this after the employee has confirmed your
        summary of it with a clear yes.

        Args:
            item: The item as named in the item list.
            quantity: How much, in the item's unit.
            site: The site that needs it, from the site list.
        """
        body = {
            "item": item,
            "quantity": quantity,
            "site": site,
            "employee_id": (self.call.speaker or {}).get("employee_id"),
            "room": self.call.room,
        }
        created = await call_api("POST", "/api/inventory/requests", json=body)
        logger.info("material request %s raised", created["reference"])
        return json.dumps(created, default=str)

    @function_tool
    async def request_status(self, reference: str | None = None) -> str:
        """Status of a material request by reference, or (no reference) the employee's
        latest requests.

        Args:
            reference: The request reference, e.g. "MR-1001".
        """
        params = {"reference": reference} if reference else {}
        if not reference:
            if employee_id := (self.call.speaker or {}).get("employee_id"):
                params["employee_id"] = employee_id
            if self.call.room:
                params["room"] = self.call.room
        found = await call_api("GET", "/api/inventory/requests", params=params)
        return json.dumps(found, default=str) if found else "No matching material request."

    @function_tool
    async def back_to_assistant(self) -> Agent:
        """Hand back to the general assistant for anything that is not about inventory."""
        logger.info("handoff: inventory -> primary")
        return PrimaryAgent(self.call, self.handoff_context())
