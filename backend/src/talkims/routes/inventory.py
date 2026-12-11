"""Inventory: stock per site, and material requests raised by voice.

The agent worker calls these endpoints; it never touches the database. A request names
the recognised caller for context, which is not verification: it is only ever
"Submitted", for a person to act on.
"""

import re
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from talkims.inventory import find_materials, find_site
from talkims.models.identity import Site
from talkims.models.inventory import Material, MaterialRequest, Stock
from talkims.platform.database import get_db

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
    materials = find_materials(db, item)
    query = (
        select(Stock, Material, Site)
        .join(Material, Material.id == Stock.material_id)
        .join(Site, Site.id == Stock.site_id)
        .where(Stock.material_id.in_([m.id for m in materials]))
        .order_by(Material.name, Site.name)
    )
    at = find_site(db, site) if site else None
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
    materials = find_materials(db, body.item)
    if len(materials) > 1:
        names = ", ".join(m.name for m in materials)
        raise HTTPException(409, f"'{body.item}' could be any of: {names}. Ask which one.")
    r = MaterialRequest(
        tenant_id=materials[0].tenant_id,
        material_id=materials[0].id,
        site_id=find_site(db, body.site).id,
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
