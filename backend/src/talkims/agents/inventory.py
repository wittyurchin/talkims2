"""The inventory specialist: stock in the plant's stores, and raising or following up
material requests.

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
    "list_parts": (
        "pk",
        "name",
        "keywords",
        "units",
        "minimum_stock",
        "in_stock",
        "default_location",
    ),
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
Say quantities with their unit, and stores and items by name, never by id.

Use your tools for every number; never guess stock or invent a request reference.

All the stock is in one plant, Govindpura Plant in Bhopal, kept in the stores listed below. \
The item and store lists were read from InvenTree when you joined, for their ids. When \
asked which stores or items there are, call list_locations or list_parts (limit 50): they \
are live, and someone may have added one since. An item or store the employee names that \
is not in the lists may be new: look it up the same way.

Checking stock: call list_stock_items with the item's part id from the item list (limit \
20), and a store's location id only if they ask about one store. If several items match \
(for example several widths of kraft reel, or the single and double pastry box), give each \
briefly or ask which one they mean. Each item has one minimum for the whole plant: if its \
stock is below it, say it is running low. Asked what is running low, call list_parts with \
filters {{"low_stock": true}}.

Raising a material request (buying more of a material from its supplier):
1. You need the item and the quantity. It goes to the item's own store unless the \
employee names another. Ask for anything missing, one question at a time.
2. Before creating it, say a one-sentence summary (quantity, unit, item) and ask the \
employee to confirm.
3. Only after they clearly say yes, call raise_material_request. If they change \
something, summarise again and wait for a yes.
4. Then tell them the reference (like PO-0007), the supplier, and that its status is \
Pending.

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
        self._stores: dict[int, str] = {}

    async def _read_catalogue(self) -> None:
        """The items and stores, with their InvenTree ids, through the MCP tools."""
        tools = {t.info.name: t for t in self._inventree.tools}
        try:
            parts, stores = await asyncio.gather(
                tools["list_parts"](raw_arguments={"limit": 100}),
                tools["list_locations"](raw_arguments={"limit": 100}),
            )
        except Exception as e:  # not connected (InvenTree down): the tools will say so too
            logger.warning("InvenTree catalogue unavailable: %s", e)
            return
        self._parts = {p["pk"]: p for p in json.loads(parts)}
        self._stores = {s["pk"]: s["name"] for s in json.loads(stores)}

    async def on_enter(self) -> None:
        """Learn the items and stores, then answer the request that brought us in."""
        await self._read_catalogue()
        items = "; ".join(
            f"{p['name']} (also called {p['keywords']}): part id {pk}, in {p['units']}, "
            f"minimum {p['minimum_stock']:g}"
            for pk, p in self._parts.items()
        )
        stores = "; ".join(f"{name}: location id {pk}" for pk, name in self._stores.items())
        self._base_instructions += f"\nItems: {items}.\nStores: {stores}."
        await self.update_instructions(f"{self._base_instructions}\n{self.call.note}")
        self.session.generate_reply()

    @function_tool
    async def raise_material_request(
        self, part_id: int, quantity: float, location_id: int | None = None
    ) -> str:
        """Create a material request: a purchase order to the item's supplier, delivered to
        its store. Only call this after the employee has confirmed your summary of it with a
        clear yes.

        Args:
            part_id: The item's part id, from the item list.
            quantity: How much, in the item's unit.
            location_id: Only if the employee named a store: its location id.
        """
        if part_id not in self._parts or (location_id and location_id not in self._stores):
            await self._read_catalogue()  # added in InvenTree during the call?
        part = self._parts.get(part_id)
        store = location_id or (part or {}).get("default_location")
        if part is None or store not in self._stores:
            raise ToolError("Unknown item or store: use the ids from the lists.")
        if quantity <= 0:
            raise ToolError("The quantity must be more than zero.")
        who = (self.call.speaker or {}).get("name") or "an unrecognised caller"
        what = f"{quantity:g} {part['units']} of {part['name']} for {self._stores[store]}"
        try:
            supplier_part = (await rest("GET", "/api/company/part/", params={
                "part": part_id, "supplier_detail": "true"}))[0]  # fmt: skip
            prices = await rest("GET", "/api/company/price-break/", params={
                "part": supplier_part["pk"]})  # fmt: skip
            order = await rest("POST", "/api/order/po/", json={
                "supplier": supplier_part["supplier"], "destination": store,
                "description": f"{what}. Material request by {who} via TalkIMS.",
            })  # fmt: skip
            await rest("POST", "/api/order/po-line/", json={
                "order": order["pk"], "part": supplier_part["pk"], "quantity": quantity,
                **({"purchase_price": prices[0]["price"],
                    "purchase_price_currency": prices[0]["price_currency"]} if prices else {}),
            })  # fmt: skip
        except (RuntimeError, IndexError, aiohttp.ClientError, TimeoutError) as e:
            logger.warning("material request failed: %s", e)
            raise ToolError("The inventory system could not take the request right now.") from e
        supplier = supplier_part["supplier_detail"]["name"]
        logger.info("material request %s raised: %s from %s", order["reference"], what, supplier)
        return json.dumps({
            "reference": order["reference"], "status": "Pending", "request": what,
            "supplier": supplier,
        })  # fmt: skip

    @function_tool
    async def back_to_assistant(self) -> Agent:
        """Hand back to the general assistant for anything that is not about inventory."""
        logger.info("handoff: inventory -> primary")
        return PrimaryAgent(self.call, self.handoff_context())
