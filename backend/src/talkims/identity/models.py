"""Identity persistence model.

The organisation is the tenant. Every other identity table carries `tenant_id`, and
every query in the identity services filters on it; the tenant always comes from a
server-side credential (device or session), never from the client.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from talkims.platform.database import Base, UUIDPrimaryKey, utcnow


class EmployeeStatus(StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"


class DeviceKind(StrEnum):
    SHARED = "shared"
    PERSONAL = "personal"


class SessionEndReason(StrEnum):
    LOGOUT = "logout"
    SWITCHED = "switched"
    EXPIRED = "expired"
    IDLE = "idle"
    ADMIN_REVOKED = "admin_revoked"
    PIN_RESET = "pin_reset"
    EMPLOYEE_INACTIVE = "employee_inactive"
    DEVICE_REVOKED = "device_revoked"
    REFRESH_REUSE = "refresh_reuse"


def _in(column: str, enum: type[StrEnum]) -> str:
    return f"{column} IN ({', '.join(repr(e.value) for e in enum)})"


class Organisation(UUIDPrimaryKey, Base):
    """A tenant."""

    __tablename__ = "organisations"

    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    is_active: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Site(UUIDPrimaryKey, Base):
    __tablename__ = "sites"
    __table_args__ = (UniqueConstraint("tenant_id", "code"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organisations.id"), index=True)
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Employee(UUIDPrimaryKey, Base):
    __tablename__ = "employees"
    __table_args__ = (
        UniqueConstraint("tenant_id", "employee_code"),
        CheckConstraint(_in("status", EmployeeStatus), name="status"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organisations.id"), index=True)
    employee_code: Mapped[str] = mapped_column(String(32))
    display_name: Mapped[str] = mapped_column(String(200))
    home_site_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sites.id"))
    locale: Mapped[str] = mapped_column(String(16), default="en-IN")
    status: Mapped[str] = mapped_column(String(16), default=EmployeeStatus.ACTIVE)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    status_changed_at: Mapped[datetime] = mapped_column(default=utcnow)

    home_site: Mapped[Site | None] = relationship(lazy="joined")
    role_assignments: Mapped[list[RoleAssignment]] = relationship(
        back_populates="employee", lazy="selectin"
    )

    @property
    def is_active(self) -> bool:
        return self.status == EmployeeStatus.ACTIVE


class Role(UUIDPrimaryKey, Base):
    """A tenant-defined role. Its permissions live in `policy` (role_permissions)."""

    __tablename__ = "roles"
    __table_args__ = (UniqueConstraint("tenant_id", "key"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organisations.id"), index=True)
    key: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class RoleAssignment(UUIDPrimaryKey, Base):
    """Employee holds a role, either organisation-wide (site_id NULL) or at one site."""

    __tablename__ = "role_assignments"
    __table_args__ = (
        UniqueConstraint("employee_id", "role_id", "site_id", postgresql_nulls_not_distinct=True),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organisations.id"), index=True)
    employee_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), index=True
    )
    role_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"))
    site_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sites.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    employee: Mapped[Employee] = relationship(back_populates="role_assignments")
    role: Mapped[Role] = relationship(lazy="joined")
    site: Mapped[Site | None] = relationship(lazy="joined")


class PinCredential(Base):
    """One row per employee. `pin_hash` is NULL until the employee sets a PIN.

    Failed attempts and the lockout live here (not in memory) so they survive restarts
    and are shared by every api process.
    """

    __tablename__ = "pin_credentials"

    employee_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), primary_key=True
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organisations.id"), index=True)
    pin_hash: Mapped[str | None] = mapped_column(String(255))
    peppered: Mapped[bool] = mapped_column(default=False)
    pin_set_at: Mapped[datetime | None]
    failed_attempts: Mapped[int] = mapped_column(default=0)
    last_failed_at: Mapped[datetime | None]
    locked_until: Mapped[datetime | None]
    lockout_count: Mapped[int] = mapped_column(default=0)


class PinSetupCode(UUIDPrimaryKey, Base):
    """One-time code that lets an employee choose a PIN (first time, or after a reset)."""

    __tablename__ = "pin_setup_codes"

    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organisations.id"), index=True)
    employee_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), index=True
    )
    code_digest: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    issued_by_employee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("employees.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]


class Device(UUIDPrimaryKey, Base):
    """A browser registered to a tenant by redeeming an admin-issued code."""

    __tablename__ = "devices"
    __table_args__ = (CheckConstraint(_in("kind", DeviceKind), name="kind"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organisations.id"), index=True)
    label: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(16))
    site_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sites.id"))
    secret_digest: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    registered_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(default=utcnow)
    revoked_at: Mapped[datetime | None]
    failed_pin_attempts: Mapped[int] = mapped_column(default=0)
    locked_until: Mapped[datetime | None]


class DeviceRegistrationCode(UUIDPrimaryKey, Base):
    __tablename__ = "device_registration_codes"
    __table_args__ = (CheckConstraint(_in("kind", DeviceKind), name="kind"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organisations.id"), index=True)
    code_digest: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    kind: Mapped[str] = mapped_column(String(16))
    site_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sites.id"))
    label: Mapped[str] = mapped_column(String(120))
    issued_by_employee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("employees.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]
    device_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("devices.id"))


class AuthSession(UUIDPrimaryKey, Base):
    """An authenticated employee session on one device.

    Tokens are opaque; only SHA-256 digests are stored. The access token is short-lived
    and rotated on refresh; the refresh token rotates on every use, and presenting the
    previous refresh token again ends the session (replay detection).
    """

    __tablename__ = "auth_sessions"
    __table_args__ = (
        CheckConstraint(
            "end_reason IS NULL OR " + _in("end_reason", SessionEndReason), name="end_reason"
        ),
        Index(
            "ix_auth_sessions_device_active",
            "device_id",
            postgresql_where=text("ended_at IS NULL"),
        ),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organisations.id"), index=True)
    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("employees.id"), index=True)
    device_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("devices.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(default=utcnow)
    idle_timeout_seconds: Mapped[int]
    absolute_expires_at: Mapped[datetime]
    access_digest: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    access_expires_at: Mapped[datetime]
    refresh_digest: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    previous_refresh_digest: Mapped[bytes | None] = mapped_column(LargeBinary(32), index=True)
    refreshed_at: Mapped[datetime | None]
    ended_at: Mapped[datetime | None]
    end_reason: Mapped[str | None] = mapped_column(String(32))

    employee: Mapped[Employee] = relationship(lazy="joined")
    device: Mapped[Device] = relationship(lazy="joined")


class WorkerSessionGrant(UUIDPrimaryKey, Base):
    """Voice-channel binding for the future LiveKit worker.

    The api puts a single-use, short-lived session reference in the agent dispatch
    metadata. The worker exchanges it (with its service token) for a session credential
    bound to the same auth session. The credential is valid only while that session is.
    """

    __tablename__ = "worker_session_grants"

    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organisations.id"), index=True)
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("auth_sessions.id", ondelete="CASCADE"), index=True
    )
    room_name: Mapped[str | None] = mapped_column(String(128))
    reference_digest: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    reference_expires_at: Mapped[datetime]
    exchanged_at: Mapped[datetime | None]
    credential_digest: Mapped[bytes | None] = mapped_column(LargeBinary(32), unique=True)
    revoked_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    session: Mapped[AuthSession] = relationship(lazy="joined")
