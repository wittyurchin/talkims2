"""The inventory specialist: stock at a site, and raising or following up material requests.

The inventory lives in InvenTree (talkims/inventree.py). Every read goes through InvenTree's
MCP plugin, live: the LLM calls four of its tools directly. The one write, raising a material
request, is a purchase order made through InvenTree's REST API (the MCP plugin is read-only).
The recognised caller is context for the conversation, never authorisation.
"""

from __future__ import annotations

import asyncio
import json
import logging

import aiohttp
from livekit.agents import NOT_GIVEN, Agent, ToolError, function_tool, mcp

from talkims.agents.primary import VOICE_RULES, Call, PrimaryAgent, VoiceAgent
from talkims.inventree import auth_header, rest
from talkims.platform.config import get_inventree_settings

logger = logging.getLogger("talkims.inventory")

# Of the plugin's 56 tools (≈65k tokens of schema), the four this agent needs, and the
# fields of each row it needs to answer (InvenTree sends ~2k characters per row).
KEEP = {
    "list_locations": ("pk", "name", "description"),
    "list_parts": ("pk", "name", "keywords", "units", "minimum_stock", "in_stock"),
    "list_stock_items": ("part", "location", "quantity"),
    "list_purchase_orders": ("reference", "status_text", "description", "creation_date"),
}
MCP_TOOLS = list(KEEP)


def brief(ctx: mcp.MCPToolResultContext) -> str:
    """A tool's result with only the fields kept: a shorter prompt, a faster reply."""
    page = json.loads(ctx.result.content[0].text)
    return json.dumps([{k: row.get(k) for k in KEEP[ctx.tool_name]} for row in page["results"]])


INVENTORY_INSTRUCTIONS = f"""\
You are TalkIMS's inventory specialist, now speaking with the employee.
{VOICE_RULES}
Say quantities with their unit, and sites and items by name, never by id.

Use your tools for every number; never guess stock or invent a request reference.

The item and site lists below were read from InvenTree when you joined, for their ids. \
When asked which sites, warehouses or items there are, call list_locations or list_parts \
(limit 50): they are live, and someone may have added one since. A site or item the \
employee names that is not in the lists may be new: look it up the same way.

Checking stock: call list_stock_items with the item's part id from the item list and, for \
one site, the site's location id (limit 20). Use the employee's own site when they don't \
name one. If you don't know their site and they didn't name one, leave out the location to \
check every site. If several items match (for example two sizes of steel bar), give each \
briefly or ask which one they mean. If a site holds less than the item's minimum, say it \
is running low there.

Raising a material request:
1. You need the item, the quantity and the site. "My site" means the employee's own site; \
if you don't know it, ask. Ask for anything missing, one question at a time.
2. Before creating it, say a one-sentence summary (quantity, unit, item, site) and ask the \
employee to confirm.
3. Only after they clearly say yes, call raise_material_request. If they change \
something, summarise again and wait for a yes.
4. Then tell them the reference (like PO-0007) and that its status is Pending.

Status of a request: call list_purchase_orders with filters {{"search": "<the reference>"}} \
if they give one, otherwise {{"search": "<the employee's full name>"}}, with ordering \
"-creation_date" and limit 3. An order's description says what was requested.

If the employee asks about something other than inventory, call back_to_assistant.
"""


def inventree_tools() -> mcp.MCPToolset:
    url = f"{get_inventree_settings().inventree_url}/plugin/inventree-mcp/mcp/"
    server = mcp.MCPServerHTTP(
        url=url, headers=auth_header(), allowed_tools=MCP_TOOLS, tool_result_resolver=brief
    )
    return mcp.MCPToolset(id="inventree", mcp_server=server)


class InventoryAgent(VoiceAgent):
    persona = "inventory"

    def __init__(self, call: Call | None = None, chat_ctx=NOT_GIVEN) -> None:
        self._inventree = inventree_tools()
        super().__init__(INVENTORY_INSTRUCTIONS, call, chat_ctx, tools=[self._inventree])
        self._parts: dict[int, dict] = {}
        self._sites: dict[int, str] = {}

    async def _read_catalogue(self) -> None:
        """The items and sites, with their InvenTree ids, through the MCP tools."""
        tools = {t.info.name: t for t in self._inventree.tools}
        try:
            parts, sites = await asyncio.gather(
                tools["list_parts"](raw_arguments={"limit": 100}),
                tools["list_locations"](raw_arguments={"limit": 100}),
            )
        except Exception as e:  # not connected (InvenTree down): the tools will say so too
            logger.warning("InvenTree catalogue unavailable: %s", e)
            return
        self._parts = {p["pk"]: p for p in json.loads(parts)}
        self._sites = {s["pk"]: s["name"] for s in json.loads(sites)}

    async def on_enter(self) -> None:
        """Learn the items and sites, then answer the request that brought us in."""
        await self._read_catalogue()
        items = "; ".join(
            f"{p['name']} (also called {p['keywords']}): part id {pk}, in {p['units']}, "
            f"minimum {p['minimum_stock']:g} per site"
            for pk, p in self._parts.items()
        )
        sites = "; ".join(f"{name}: location id {pk}" for pk, name in self._sites.items())
        # The employee's own site comes with the voice-recognition note (call.note).
        self._base_instructions += f"\nItems: {items}.\nSites: {sites}."
        await self.update_instructions(f"{self._base_instructions}\n{self.call.note}")
        self.session.generate_reply()

    @function_tool
    async def raise_material_request(self, part_id: int, quantity: float, location_id: int) -> str:
        """Create a material request (an InvenTree purchase order, delivered to the site).
        Only call this after the employee has confirmed your summary of it with a clear yes.

        Args:
            part_id: The item's part id, from the item list.
            quantity: How much, in the item's unit.
            location_id: The site that needs it: its location id, from the site list.
        """
        if part_id not in self._parts or location_id not in self._sites:
            await self._read_catalogue()  # added in InvenTree during the call?
        part, site = self._parts.get(part_id), self._sites.get(location_id)
        if part is None or site is None:
            raise ToolError("Unknown item or site: use the ids from the lists.")
        if quantity <= 0:
            raise ToolError("The quantity must be more than zero.")
        who = (self.call.speaker or {}).get("name") or "an unrecognised caller"
        what = f"{quantity:g} {part['units']} of {part['name']} for {site}"
        try:
            supplier_part = (await rest("GET", "/api/company/part/", params={"part": part_id}))[0]
            order = await rest("POST", "/api/order/po/", json={
                "supplier": supplier_part["supplier"], "destination": location_id,
                "description": f"{what}. Material request by {who} via TalkIMS.",
            })  # fmt: skip
            await rest("POST", "/api/order/po-line/", json={
                "order": order["pk"], "part": supplier_part["pk"], "quantity": quantity,
            })  # fmt: skip
        except (RuntimeError, IndexError, aiohttp.ClientError, TimeoutError) as e:
            logger.warning("material request failed: %s", e)
            raise ToolError("The inventory system could not take the request right now.") from e
        logger.info("material request %s raised: %s", order["reference"], what)
        return json.dumps({"reference": order["reference"], "status": "Pending", "request": what})

    @function_tool
    async def back_to_assistant(self) -> Agent:
        """Hand back to the general assistant for anything that is not about inventory."""
        logger.info("handoff: inventory -> primary")
        return PrimaryAgent(self.call, self.handoff_context())
