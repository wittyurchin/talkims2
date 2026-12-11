"""Inventory: stock per site, and material requests raised by voice.

Demo data only (see SEED). The agent worker calls these endpoints; it never touches the
database. A request names the recognised caller for context, which is not verification:
it is only ever "Submitted", for a person to act on.
"""

import re
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Float, ForeignKey, Identity, String, or_, select
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from talkims.identity.models import Employee, Organisation, Site
from talkims.platform.database import Base, get_db, utcnow


class Material(Base):
    __tablename__ = "materials"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organisations.id"))
    name: Mapped[str] = mapped_column(String(200))
    aliases: Mapped[str] = mapped_column(String(500), default="")  # other words people use
    unit: Mapped[str] = mapped_column(String(32))


class Stock(Base):
    __tablename__ = "stock"
    material_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("materials.id", ondelete="CASCADE"), primary_key=True
    )
    site_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sites.id"), primary_key=True)
    quantity: Mapped[float] = mapped_column(Float)
    minimum: Mapped[float] = mapped_column(Float)  # below this, the site is running low


class MaterialRequest(Base):
    __tablename__ = "material_requests"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    number: Mapped[int] = mapped_column(Identity(start=1001), unique=True)  # MR-1001
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organisations.id"))
    material_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("materials.id", ondelete="CASCADE"))
    site_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sites.id"))
    quantity: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(32), default="Submitted")
    # Who the caller was recognised as (not verified), and the call it was raised in.
    employee_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("employees.id", ondelete="SET NULL")
    )
    room: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    material: Mapped[Material] = relationship(lazy="joined")
    site: Mapped[Site] = relationship(lazy="joined")
    employee: Mapped[Employee | None] = relationship(lazy="joined")


# --- finding things by what people call them --------------------------------------------


def _words(text: str) -> set[str]:
    return {w.removesuffix("s") for w in re.findall(r"[^\W_]+", text.lower()) if len(w) > 1}


def _matches(query: str, items: list, text) -> list:
    """Items whose words include every word of the query ('steel' -> both steel bars)."""
    q = _words(query)
    if exact := [i for i in items if text(i).lower() == query.strip().lower()]:
        return exact
    return [i for i in items if q and q <= _words(text(i))]


def _site(db: Session, name: str) -> Site:
    sites = list(db.scalars(select(Site).order_by(Site.name)))
    found = _matches(name, sites, lambda s: s.name)
    if len(found) != 1:
        raise HTTPException(
            404, f"No single site matches '{name}'. Sites: {', '.join(s.name for s in sites)}."
        )
    return found[0]


def _materials(db: Session, name: str) -> list[Material]:
    materials = list(db.scalars(select(Material).order_by(Material.name)))
    found = _matches(name, materials, lambda m: f"{m.name} {m.aliases}")
    if not found:
        raise HTTPException(
            404, f"No item matches '{name}'. Items: {', '.join(m.name for m in materials)}."
        )
    return found


# --- HTTP ----------------------------------------------------------------------------

router = APIRouter(prefix="/api/inventory", tags=["inventory"])


@router.get("")
def catalogue(db: Session = Depends(get_db)) -> dict:
    """What the inventory specialist needs to know up front: items and sites."""
    return {
        "items": [
            {"name": m.name, "unit": m.unit}
            for m in db.scalars(select(Material).order_by(Material.name))
        ],
        "sites": list(db.scalars(select(Site.name).order_by(Site.name))),
    }


@router.get("/stock")
def stock(item: str, site: str | None = None, db: Session = Depends(get_db)) -> list[dict]:
    """Quantities of the matching items, at one site or at every site that holds them."""
    materials = _materials(db, item)
    query = (
        select(Stock, Material, Site)
        .join(Material, Material.id == Stock.material_id)
        .join(Site, Site.id == Stock.site_id)
        .where(Stock.material_id.in_([m.id for m in materials]))
        .order_by(Material.name, Site.name)
    )
    at = _site(db, site) if site else None
    if at:
        query = query.where(Stock.site_id == at.id)
    rows = [
        {
            "item": m.name,
            "site": s.name,
            "quantity": st.quantity,
            "unit": m.unit,
            "minimum": st.minimum,
            "running_low": st.quantity < st.minimum,
        }
        for st, m, s in db.execute(query)
    ]
    if not rows:  # the item exists but holds none of it
        where = at.name if at else "any site"
        return [{"item": m.name, "site": where, "quantity": 0, "unit": m.unit} for m in materials]
    return rows


class RequestIn(BaseModel):
    item: str = Field(min_length=1)
    quantity: float = Field(gt=0)
    site: str = Field(min_length=1)
    employee_id: uuid.UUID | None = None
    room: str | None = Field(default=None, max_length=128)


def _out(r: MaterialRequest) -> dict:
    return {
        "reference": f"MR-{r.number}",
        "item": r.material.name,
        "quantity": r.quantity,
        "unit": r.material.unit,
        "site": r.site.name,
        "status": r.status,
        "requested_by": r.employee.name if r.employee else None,
        "created_at": r.created_at,
    }


@router.post("/requests")
def raise_request(body: RequestIn, db: Session = Depends(get_db)) -> dict:
    materials = _materials(db, body.item)
    if len(materials) > 1:
        names = ", ".join(m.name for m in materials)
        raise HTTPException(409, f"'{body.item}' could be any of: {names}. Ask which one.")
    r = MaterialRequest(
        tenant_id=materials[0].tenant_id,
        material_id=materials[0].id,
        site_id=_site(db, body.site).id,
        quantity=body.quantity,
        employee_id=body.employee_id,
        room=body.room,
    )
    db.add(r)
    db.commit()
    return _out(r)


@router.get("/requests")
def find_requests(
    reference: str | None = None,
    employee_id: uuid.UUID | None = None,
    room: str | None = None,
    db: Session = Depends(get_db),
) -> list[dict]:
    """One request by reference ('MR-1001', 'mr 1001', '1001'), else the latest few
    raised by this employee or in this call."""
    query = select(MaterialRequest).order_by(MaterialRequest.number.desc()).limit(5)
    if reference:
        digits = re.sub(r"\D", "", reference)
        if not digits:
            raise HTTPException(422, "A reference looks like MR-1001.")
        query = query.where(MaterialRequest.number == int(digits))
    elif employee_id or room:
        query = query.where(
            or_(MaterialRequest.employee_id == employee_id, MaterialRequest.room == room)
        )
    else:
        raise HTTPException(422, "Give a reference, or ask the employee for it.")
    return [_out(r) for r in db.scalars(query)]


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
