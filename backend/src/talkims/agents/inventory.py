"""The inventory specialist: stock in the plant's stores, material requests, and the
production (build) orders on the floor: what to make, the material each needs, and
reporting what was made.

The inventory lives in InvenTree (talkims/inventree.py). Every read goes through InvenTree's
MCP plugin, live: the LLM calls six of its tools directly. The two writes go through
InvenTree's REST API (the MCP plugin is read-only): raising a material request (a purchase
order) and reporting production on a build order. The recognised caller is context for the
conversation, never authorisation: a write needs the employee's PIN (agents/pin.py).
"""

from __future__ import annotations

import asyncio
import json
import logging

import aiohttp
from livekit.agents import NOT_GIVEN, ToolError, function_tool, mcp
from pydantic import BaseModel

from talkims.agents.pin import PinCheck
from talkims.agents.primary import VOICE_RULES, Call, VoiceAgent
from talkims.inventree import auth_header, rest
from talkims.platform.config import get_inventree_settings

logger = logging.getLogger("talkims.inventory")

# Of the plugin's 56 tools (≈65k tokens of schema), the six this agent needs, and the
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
        "purchaseable",
    ),
    "list_stock_items": ("part", "location", "quantity"),
    "list_purchase_orders": ("reference", "status_text", "description", "creation_date"),
    "list_build_orders": (
        "pk",
        "reference",
        "title",
        "part",
        "quantity",
        "completed",
        "status_text",
        "target_date",
    ),
    "list_build_lines": ("part", "quantity", "consumed", "available_stock", "consumable"),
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

Raising a material request (buying more of a material from its supplier). Only bought-in \
materials can be requested: a finished item (purchaseable false) is made in the plant \
against a production order, so say that instead:
1. You need the item and the quantity. It goes to the item's own store unless the \
employee names another. Ask for anything missing, one question at a time.
2. Before creating it, say a one-sentence summary (quantity, unit, item) and ask the \
employee to confirm.
3. After they clearly say yes, ask for their 6-digit PIN (unless they already gave it in \
this call) and call confirm_pin. If you don't know who they are, ask their name too. If \
the PIN is wrong, say so and ask again.
4. Then call raise_material_request. If they change something, summarise again and wait \
for a yes.
5. Tell them the reference (like PO-0007), the supplier, and that its status is Pending.

Status of a request: call list_purchase_orders with filters {{"search": "<the reference>"}} \
if they give one, otherwise {{"search": "<the employee's full name>"}}, with ordering \
"-creation_date" and limit 3. An order's description says what was requested.

Production orders (build orders, references like BO-0003): each makes a quantity of one \
finished item for a customer.
- What is to be made, or the status of production: call list_build_orders with \
outstanding true, ordering "target_date" and limit 10. For each say the item, the quantity \
ordered, how many are made so far (completed), the status (Pending means not started, \
Production means running) and the due date. If there are more than three, give the three \
due soonest and say how many more there are.
- Material an order needs: call list_build_lines with build set to the order's pk (limit \
20). A line's quantity is the total that order needs of that part, consumed is what has \
been used so far, available_stock is what the stores have. Give the lines where consumable \
is false (the board and paper) by item name and unit; mention inks and chemicals only if \
asked. If available_stock is less than the quantity still needed, say that material is short.

Reporting production (at the end of a shift or a job):
1. You need the order, the good quantity produced and the wastage (pieces rejected; zero \
is fine). Ask how much raw material was used; if they say it went as per standard or \
don't know, leave materials_used out and the standard amount is booked. Ask for anything \
missing, one question at a time.
2. Say a one-sentence summary (order's item, produced, wastage, material used) and ask the \
employee to confirm.
3. After a clear yes, ask for their 6-digit PIN (unless they already gave it in this call) \
and call confirm_pin, then call report_production.
4. Tell them the total made so far out of the order's quantity, how many remain, and the \
order's status.

Never read out a PIN.

"""


class MaterialUsed(BaseModel):
    part_id: int  # the raw material's part id, from the item list
    quantity: float  # how much was used, in the item's unit


def inventree_tools() -> mcp.MCPToolset:
    url = f"{get_inventree_settings().inventree_url}/plugin/inventree-mcp/mcp/"
    server = mcp.MCPServerHTTP(
        url=url, headers=auth_header(), allowed_tools=MCP_TOOLS, tool_result_resolver=brief
    )
    return mcp.MCPToolset(id="inventree", mcp_server=server)


class InventoryAgent(PinCheck, VoiceAgent):
    capability = "inventory"

    def __init__(self, call: Call | None = None, chat_ctx=NOT_GIVEN, note: str = "") -> None:
        self._inventree = inventree_tools()
        super().__init__(INVENTORY_INSTRUCTIONS, call, chat_ctx, note, tools=[self._inventree])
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
        await super().on_enter()

    @function_tool
    async def raise_material_request(
        self, part_id: int, quantity: float, location_id: int | None = None
    ) -> str:
        """Create a material request: a purchase order to the item's supplier, delivered to
        its store. Only after the employee confirmed your summary of it with a clear yes, and
        confirm_pin succeeded in this call.

        Args:
            part_id: The item's part id, from the item list.
            quantity: How much, in the item's unit.
            location_id: Only if the employee named a store: its location id.
        """
        who = self._pinned()["name"]  # the PIN, not the voice, says who asked
        if part_id not in self._parts or (location_id and location_id not in self._stores):
            await self._read_catalogue()  # added in InvenTree during the call?
        part = self._parts.get(part_id)
        store = location_id or (part or {}).get("default_location")
        if part is None or store not in self._stores:
            raise ToolError("Unknown item or store: use the ids from the lists.")
        if quantity <= 0:
            raise ToolError("The quantity must be more than zero.")
        if not part["purchaseable"]:  # a carton we make: it has no supplier
            raise ToolError(f"{part['name']} is made in the plant, not bought from a supplier.")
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
    async def report_production(
        self,
        build_id: int,
        produced: float,
        wasted: float = 0,
        materials_used: list[MaterialUsed] | None = None,
    ) -> str:
        """Report production on a build order: the good pieces made go into finished stock,
        the wastage is recorded as rejected, the raw material used leaves the stores, and
        the order's status moves on (Production, then Complete when its quantity is made).
        Only after the employee confirmed your summary with a clear yes, and confirm_pin
        succeeded in this call.

        Args:
            build_id: The build order's pk, from list_build_orders.
            produced: Good pieces made now (not the running total).
            wasted: Pieces rejected or scrapped now.
            materials_used: The raw material used, if the employee said how much. Leave it
                out to book the standard amount for the pieces made and wasted.
        """
        who = self._pinned()["name"]  # the PIN, not the voice, says who reported
        if produced < 0 or wasted < 0 or produced + wasted <= 0:
            raise ToolError("Produced and wasted cannot be negative, and one must be above 0.")
        note = {"notes": f"Reported by {who} via TalkIMS"}
        path = f"/api/build/{build_id}"
        try:
            build = await rest("GET", f"{path}/")
            if build["status_text"] not in ("Pending", "Production", "On Hold"):
                raise ToolError(f"{build['reference']} is already {build['status_text']}.")
            lines = {
                ln["part"]: ln
                for ln in await rest("GET", "/api/build/line/", params={"build": build_id})
            }
            if materials_used is None:  # the bill of materials, for the pieces run
                share = (produced + wasted) / build["quantity"]
                materials_used = [
                    MaterialUsed(part_id=part, quantity=round(ln["quantity"] * share, 2))
                    for part, ln in lines.items()
                    if not ln["consumable"]
                ]
            if any(m.part_id not in self._parts for m in materials_used):
                await self._read_catalogue()
            taken = []  # (material, its stock item): checked before anything is written
            for m in materials_used:
                part = self._parts.get(m.part_id)
                if part is None or m.quantity <= 0:
                    raise ToolError("Unknown material or quantity: use ids from the item list.")
                stock = await rest(
                    "GET", "/api/stock/", params={"part": m.part_id, "in_stock": "true"}
                )
                item = max(stock, key=lambda s: s["quantity"], default=None)
                if item is None or item["quantity"] < m.quantity:
                    have = item["quantity"] if item else 0
                    raise ToolError(
                        f"Only {have:g} {part['units']} of {part['name']} in stock: "
                        f"cannot book {m.quantity:g}."
                    )
                taken.append((m, item["pk"]))

            if build["status_text"] != "Production":
                await rest("POST", f"{path}/issue/", json={})
            for m, stock_pk in taken:
                if (ln := lines.get(m.part_id)) and not ln["consumable"]:
                    # On the order's own line, so InvenTree shows it as consumed by the order.
                    await rest("POST", f"{path}/allocate/", json={"items": [
                        {"build_line": ln["pk"], "stock_item": stock_pk, "quantity": m.quantity}
                    ]})  # fmt: skip
                    await rest("POST", f"{path}/consume/", json={
                        "lines": [{"build_line": ln["pk"]}], **note})  # fmt: skip
                else:  # inks and chemicals, or a material not on the order's bill
                    await rest("POST", "/api/stock/remove/", json={
                        "items": [{"pk": stock_pk, "quantity": m.quantity}],
                        "notes": f"Used on {build['reference']}. {note['notes']}"})  # fmt: skip
            store = {
                "location": build["destination"] or self._parts[build["part"]]["default_location"]
            }
            for quantity, action, extra in [
                (produced, "complete", {"accept_incomplete_allocation": True}),
                (wasted, "scrap-outputs", {"discard_allocations": True}),
            ]:
                if quantity > 0:
                    [out] = await rest(
                        "POST", f"{path}/create-output/", json={"quantity": quantity}
                    )
                    await rest("POST", f"{path}/{action}/", json={
                        "outputs": [{"output": out["pk"], "quantity": quantity}],
                        **store, **extra, **note})  # fmt: skip
            if build["completed"] + produced >= build["quantity"]:
                await rest("POST", f"{path}/finish/", json={
                    "accept_unallocated": True, "accept_overallocated": "accept"})  # fmt: skip
            build = await rest("GET", f"{path}/")
        except (RuntimeError, KeyError, aiohttp.ClientError, TimeoutError) as e:
            logger.warning("production report on build %s failed: %s", build_id, e)
            raise ToolError("The inventory system could not take the report right now.") from e
        logger.info("%s: %g produced, %g wasted, by %s", build["reference"], produced, wasted, who)
        return json.dumps({
            "reference": build["reference"], "item": build["part_name"],
            "status": build["status_text"], "produced_now": produced, "wasted_now": wasted,
            "made_so_far": build["completed"], "ordered": build["quantity"],
            "remaining": max(build["quantity"] - build["completed"], 0),
            "material_used": [
                f"{m.quantity:g} {self._parts[m.part_id]['units']} of "
                f"{self._parts[m.part_id]['name']}" for m, _ in taken],
        })  # fmt: skip
