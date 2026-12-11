"""Inventory tables: materials, stock per site, and material requests."""

import uuid
from datetime import datetime

from sqlalchemy import Float, ForeignKey, Identity, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from talkims.identity.models import Employee, Site
from talkims.platform.database import Base, utcnow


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
