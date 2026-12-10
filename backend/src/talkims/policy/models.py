"""Tenant role → permission mappings (owned by `policy`, blueprint section 8)."""

from __future__ import annotations

import uuid

from sqlalchemy import CheckConstraint, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from talkims.platform.database import Base, UUIDPrimaryKey
from talkims.policy.catalogue import Scope


class RolePermission(UUIDPrimaryKey, Base):
    __tablename__ = "role_permissions"
    __table_args__ = (
        UniqueConstraint("role_id", "permission", "scope"),
        CheckConstraint("scope IN (" + ", ".join(repr(s.value) for s in Scope) + ")", name="scope"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organisations.id"), index=True)
    role_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("roles.id", ondelete="CASCADE"), index=True
    )
    permission: Mapped[str] = mapped_column(String(100))
    scope: Mapped[str] = mapped_column(String(16))
