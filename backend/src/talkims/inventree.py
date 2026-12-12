"""InvenTree, the inventory system: its REST API, and the demo stock it is seeded with.

The inventory agent reads stock through InvenTree's MCP plugin and writes (a material
request = a purchase order) through rest(). Seed a fresh InvenTree (deploy/inventree):

    uv run python -m talkims.inventree
"""

from __future__ import annotations

import asyncio

import aiohttp

from talkims.platform.config import get_inventree_settings

CATEGORY = "Construction materials"
SUPPLIER = "Shree Building Supplies"

# name, other words people use (InvenTree keywords, searched), unit, minimum per site,
# {site: quantity}
SEED = [
    ("Cement OPC 53 grade", "cement bag", "bags", 150,
     {"Pune Site": 420, "Chakan Warehouse": 1850, "Nashik Site": 60}),
    ("TMT steel bar 12 mm", "steel rod sariya saria", "tonnes", 10,
     {"Pune Site": 18.5, "Chakan Warehouse": 64}),
    ("TMT steel bar 16 mm", "steel rod sariya saria", "tonnes", 8,
     {"Pune Site": 6, "Chakan Warehouse": 41, "Nashik Site": 12}),
    ("River sand", "reti", "cubic metres", 20, {"Pune Site": 35, "Nashik Site": 48}),
    ("Red clay bricks", "brick eet", "pieces", 5000,
     {"Pune Site": 12000, "Chakan Warehouse": 40000}),
    ("Electrical cable 2.5 sq mm", "electric wire wiring", "metres", 500,
     {"Pune Site": 150, "Chakan Warehouse": 3000}),
    ("PVC pipe 4 inch", "pipe plumbing", "pieces", 40,
     {"Chakan Warehouse": 220, "Nashik Site": 35}),
]  # fmt: skip


def auth_header() -> dict[str, str]:
    s = get_inventree_settings()
    login = aiohttp.encode_basic_auth(s.inventree_user, s.inventree_password.get_secret_value())
    return {"Authorization": login}


async def rest(method: str, path: str, **kwargs) -> dict | list:
    """One InvenTree REST call (path like "/api/part/"); raises on an error status."""
    url = f"{get_inventree_settings().inventree_url}{path}"
    timeout = aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(headers=auth_header(), timeout=timeout) as http:
        async with http.request(method, url, **kwargs) as r:
            body = await r.json(content_type=None)
            if r.status >= 400:
                raise RuntimeError(f"InvenTree {method} {path} answered {r.status}: {body}")
            return body


async def seed() -> bool:
    """Seed the demo category, sites, supplier, materials and stock once."""
    if await rest("GET", "/api/part/category/", params={"name": CATEGORY}):
        return False
    category = await rest("POST", "/api/part/category/", json={"name": CATEGORY})
    sites = {}
    for site in sorted({s for *_, stock_at in SEED for s in stock_at}):
        sites[site] = await rest("POST", "/api/stock/location/", json={"name": site})
    supplier = await rest("POST", "/api/company/", json={"name": SUPPLIER, "is_supplier": True})
    for n, (name, keywords, unit, minimum, stock_at) in enumerate(SEED, start=1):
        part = await rest("POST", "/api/part/", json={
            "name": name, "keywords": keywords, "units": unit, "minimum_stock": minimum,
            "category": category["pk"], "purchaseable": True, "component": False,
        })  # fmt: skip
        await rest("POST", "/api/company/part/", json={
            "part": part["pk"], "supplier": supplier["pk"], "SKU": f"SBS-{n:03d}",
        })  # fmt: skip
        for site, quantity in stock_at.items():
            await rest("POST", "/api/stock/", json={
                "part": part["pk"], "location": sites[site]["pk"], "quantity": quantity,
            })  # fmt: skip
    return True


if __name__ == "__main__":
    print("InvenTree seeded." if asyncio.run(seed()) else "InvenTree already seeded.")
