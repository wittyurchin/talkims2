"""Inventory: finding items and sites by what people call them, and the demo stock.

Demo data only (see SEED). HTTP: routes/inventory.py.
"""

import re

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from talkims.models.identity import Organisation, Site
from talkims.models.inventory import Material, Stock

# --- finding things by what people call them --------------------------------------------


def _words(text: str) -> set[str]:
    return {w.removesuffix("s") for w in re.findall(r"[^\W_]+", text.lower()) if len(w) > 1}


def _matches(query: str, items: list, text) -> list:
    """Items whose words include every word of the query ('steel' -> both steel bars)."""
    q = _words(query)
    if exact := [i for i in items if text(i).lower() == query.strip().lower()]:
        return exact
    return [i for i in items if q and q <= _words(text(i))]


def find_site(db: Session, name: str) -> Site:
    sites = list(db.scalars(select(Site).order_by(Site.name)))
    found = _matches(name, sites, lambda s: s.name)
    if len(found) != 1:
        raise HTTPException(
            404, f"No single site matches '{name}'. Sites: {', '.join(s.name for s in sites)}."
        )
    return found[0]


def find_materials(db: Session, name: str) -> list[Material]:
    materials = list(db.scalars(select(Material).order_by(Material.name)))
    found = _matches(name, materials, lambda m: f"{m.name} {m.aliases}")
    if not found:
        raise HTTPException(
            404, f"No item matches '{name}'. Items: {', '.join(m.name for m in materials)}."
        )
    return found


# --- demo data -----------------------------------------------------------------------

# name, other words, unit, {site: (quantity, minimum)}
SEED = [
    ("Cement OPC 53 grade", "cement bag", "bags",
     {"Pune Site": (420, 200), "Chakan Warehouse": (1850, 500), "Nashik Site": (60, 150)}),
    ("TMT steel bar 12 mm", "steel rod sariya saria", "tonnes",
     {"Pune Site": (18.5, 10), "Chakan Warehouse": (64, 20)}),
    ("TMT steel bar 16 mm", "steel rod sariya saria", "tonnes",
     {"Pune Site": (6, 8), "Chakan Warehouse": (41, 20), "Nashik Site": (12, 8)}),
    ("River sand", "reti", "cubic metres",
     {"Pune Site": (35, 20), "Nashik Site": (48, 20)}),
    ("Red clay bricks", "brick eet", "pieces",
     {"Pune Site": (12000, 5000), "Chakan Warehouse": (40000, 10000)}),
    ("Electrical cable 2.5 sq mm", "electric wire wiring", "metres",
     {"Pune Site": (150, 500), "Chakan Warehouse": (3000, 1000)}),
    ("PVC pipe 4 inch", "pipe plumbing", "lengths",
     {"Chakan Warehouse": (220, 50), "Nashik Site": (35, 40)}),
]  # fmt: skip


def seed_inventory(db: Session) -> bool:
    """Seed materials and stock once; adds Nashik Site if missing."""
    org = db.scalar(select(Organisation))
    if org is None or db.scalar(select(Material.id)):
        return False
    sites = {s.name: s for s in db.scalars(select(Site))}
    if "Nashik Site" not in sites:
        sites["Nashik Site"] = Site(tenant_id=org.id, name="Nashik Site")
        db.add(sites["Nashik Site"])
        db.flush()
    for name, aliases, unit, stock_at in SEED:
        m = Material(tenant_id=org.id, name=name, aliases=aliases, unit=unit)
        db.add(m)
        db.flush()
        for site, (quantity, minimum) in stock_at.items():
            db.add(
                Stock(material_id=m.id, site_id=sites[site].id, quantity=quantity, minimum=minimum)
            )  # noqa: E501
    db.commit()
    return True
