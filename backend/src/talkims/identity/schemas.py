"""HTTP request/response shapes for the identity API."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from talkims.identity.context import RequestContext, SiteRef


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- requests ---------------------------------------------------------------------------


class DeviceRegisterIn(_In):
    code: str = Field(min_length=4, max_length=32)
    label: str | None = Field(default=None, max_length=120)


class LoginIn(_In):
    employee_id: uuid.UUID
    # Length is bounded but not validated here, so a malformed PIN is a counted failure
    # rather than a free 422 probe.
    pin: str = Field(min_length=1, max_length=16, repr=False)


class PinSetupIn(_In):
    employee_id: uuid.UUID
    setup_code: str = Field(min_length=4, max_length=32, repr=False)
    new_pin: str = Field(min_length=1, max_length=16, repr=False)


class EmployeeStatusIn(_In):
    status: Literal["active", "inactive"]


class DeviceCodeIn(_In):
    kind: Literal["shared", "personal"]
    label: str = Field(min_length=1, max_length=120)
    site_id: uuid.UUID | None = None


class ReferenceExchangeIn(_In):
    session_reference: str = Field(min_length=8, max_length=128, repr=False)
    room_name: str | None = Field(default=None, max_length=128)


class IntrospectIn(_In):
    session_credential: str = Field(min_length=8, max_length=128, repr=False)
    record_activity: bool = False


# --- responses --------------------------------------------------------------------------


class SiteOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str

    @classmethod
    def of(cls, s: SiteRef | None) -> SiteOut | None:
        return cls(id=s.id, code=s.code, name=s.name) if s else None


class RoleOut(BaseModel):
    key: str
    name: str
    site: SiteOut | None


class GrantOut(BaseModel):
    permission: str
    scope: str
    site_ids: list[uuid.UUID]


class OrganisationOut(BaseModel):
    id: uuid.UUID
    name: str


class EmployeeIdentityOut(BaseModel):
    id: uuid.UUID
    code: str
    display_name: str
    locale: str


class SessionInfoOut(BaseModel):
    id: uuid.UUID
    device_id: uuid.UUID
    device_kind: str
    created_at: datetime
    expires_at: datetime
    idle_expires_at: datetime
    idle_timeout_seconds: int


class AuthContextOut(BaseModel):
    organisation: OrganisationOut
    employee: EmployeeIdentityOut
    home_site: SiteOut | None
    sites: list[SiteOut]
    roles: list[RoleOut]
    permissions: list[GrantOut]
    session: SessionInfoOut

    @classmethod
    def of(cls, ctx: RequestContext) -> AuthContextOut:
        return cls(
            organisation=OrganisationOut(id=ctx.tenant_id, name=ctx.organisation_name),
            employee=EmployeeIdentityOut(
                id=ctx.employee_id,
                code=ctx.employee_code,
                display_name=ctx.display_name,
                locale=ctx.locale,
            ),
            home_site=SiteOut.of(ctx.home_site),
            sites=[SiteOut.of(s) for s in ctx.sites],  # type: ignore[misc]
            roles=[RoleOut(key=r.key, name=r.name, site=SiteOut.of(r.site)) for r in ctx.roles],
            permissions=[
                GrantOut(permission=g.permission, scope=g.scope, site_ids=sorted(g.site_ids))
                for g in ctx.grants
            ],
            session=SessionInfoOut(
                id=ctx.session_id,
                device_id=ctx.device_id,
                device_kind=ctx.device_kind,
                created_at=ctx.session_created_at,
                expires_at=ctx.session_expires_at,
                idle_expires_at=ctx.idle_expires_at,
                idle_timeout_seconds=ctx.idle_timeout_seconds,
            ),
        )


class TokenOut(BaseModel):
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"
    access_expires_at: datetime
    context: AuthContextOut


class DeviceOut(BaseModel):
    id: uuid.UUID
    label: str
    kind: str
    organisation: OrganisationOut
    site: SiteOut | None


class LoginCandidateOut(BaseModel):
    id: uuid.UUID
    display_name: str
    employee_code: str
    site_name: str | None
    pin_set: bool
    locked_until: datetime | None


class AdminEmployeeOut(BaseModel):
    id: uuid.UUID
    employee_code: str
    display_name: str
    status: str
    home_site: SiteOut | None
    roles: list[RoleOut]


class SetupCodeOut(BaseModel):
    setup_code: str
    expires_at: datetime


class DeviceCodeOut(BaseModel):
    registration_code: str
    expires_at: datetime


class RevokedOut(BaseModel):
    sessions_revoked: int


class WorkerSessionOut(BaseModel):
    session_credential: str
    context: dict


class IntrospectOut(BaseModel):
    active: bool
    reason: str | None = None
    context: dict | None = None
