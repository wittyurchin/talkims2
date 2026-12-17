"""Setup tab: links to the business systems, and the AI colleagues' names.

Anyone may read it (the agent worker reads the names at the start of each call); only an
admin may rename the colleagues (backend check).
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from talkims import colleagues
from talkims.identity import service
from talkims.models.identity import AuthSession, Organisation
from talkims.platform.config import get_horilla_settings, get_inventree_settings
from talkims.platform.database import get_db
from talkims.routes.identity import current_session

router = APIRouter(prefix="/api/setup", tags=["setup"])
Name = Field(min_length=1, max_length=40)


class Names(BaseModel):
    general: str = Name
    inventory: str = Name
    hr: str = Name
    maintenance: str = Name


def names(db: Session) -> dict[str, str]:
    """The names saved on the Setup page ({} before any are, or with no organisation)."""
    return dict(db.scalar(select(Organisation.colleague_names)) or {})


def _setup(saved: dict[str, str]) -> dict:
    return {
        "links": {
            "inventree": get_inventree_settings().inventree_site_url,
            "hr": get_horilla_settings().horilla_site_url,
        },
        "colleagues": {
            c: {"name": v["name"], "role": v["role"]}
            for c, v in colleagues.colleagues(saved).items()
        },
    }


@router.get("")
def setup(db: Session = Depends(get_db)) -> dict:
    return _setup(names(db))


@router.put("/colleagues")
def rename(
    body: Names, s: AuthSession = Depends(current_session), db: Session = Depends(get_db)
) -> dict:
    who = service.identity_of(s)
    service.require(who, "setup.manage")
    new = {c: " ".join(n.split()) for c, n in body.model_dump().items()}
    try:
        colleagues.colleagues(new)  # blank or shared names
    except ValueError as e:
        raise HTTPException(422, "Each colleague needs their own name.") from e
    org = db.get(Organisation, who.tenant_id)
    org.colleague_names = new
    db.commit()
    return _setup(new)
