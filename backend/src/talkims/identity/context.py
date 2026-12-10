"""RequestContext: who is acting, built by `identity` from a server-side session.

Blueprint section 2: every business operation carries a RequestContext (tenant,
employee, session, roles, site, locale, correlation ID). It is never produced by an LLM
or taken from client input. It satisfies `policy.Subject`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from talkims.identity.models import AuthSession, Employee, Organisation, Site
from talkims.policy import Grant, RoleBinding, load_grants


@dataclass(frozen=True)
class SiteRef:
    id: uuid.UUID
    code: str
    name: str


@dataclass(frozen=True)
class RoleRef:
    key: str
    name: str
    site: SiteRef | None  # None: organisation-wide


@dataclass(frozen=True)
class RequestContext:
    tenant_id: uuid.UUID
    organisation_slug: str
    organisation_name: str
    employee_id: uuid.UUID
    employee_code: str
    display_name: str
    locale: str
    home_site: SiteRef | None
    sites: tuple[SiteRef, ...]
    roles: tuple[RoleRef, ...]
    grants: tuple[Grant, ...]
    session_id: uuid.UUID
    device_id: uuid.UUID
    device_kind: str
    session_created_at: datetime
    session_expires_at: datetime  # absolute limit
    idle_timeout_seconds: int
    last_seen_at: datetime
    correlation_id: str | None = None

    @property
    def idle_expires_at(self) -> datetime:
        return self.last_seen_at + timedelta(seconds=self.idle_timeout_seconds)

    @property
    def entitled_specialists(self) -> tuple[str, ...]:
        held = {g.permission for g in self.grants}
        return tuple(d for d in ("inventory", "hr", "accounts") if f"{d}.access" in held)


def _site(s: Site | None) -> SiteRef | None:
    return SiteRef(s.id, s.code, s.name) if s else None


def build_context(
    db: Session, session: AuthSession, *, correlation_id: str | None = None
) -> RequestContext:
    """Rebuild the context from the identity store (roles may have changed since login)."""
    employee: Employee = session.employee
    org = db.get(Organisation, session.tenant_id)
    assert org is not None

    assignments = [a for a in employee.role_assignments if a.tenant_id == session.tenant_id]
    roles = tuple(
        sorted(
            (RoleRef(a.role.key, a.role.name, _site(a.site)) for a in assignments),
            key=lambda r: (r.key, r.site.code if r.site else ""),
        )
    )
    sites: dict[uuid.UUID, SiteRef] = {}
    home = _site(employee.home_site)
    if home:
        sites[home.id] = home
    for a in assignments:
        if a.site is not None:
            sites.setdefault(a.site.id, _site(a.site))  # type: ignore[arg-type]

    grants = load_grants(
        db,
        session.tenant_id,
        (RoleBinding(a.role_id, a.site_id) for a in assignments),
        employee.home_site_id,
    )
    return RequestContext(
        tenant_id=org.id,
        organisation_slug=org.slug,
        organisation_name=org.name,
        employee_id=employee.id,
        employee_code=employee.employee_code,
        display_name=employee.display_name,
        locale=employee.locale,
        home_site=home,
        sites=tuple(sorted(sites.values(), key=lambda s: s.code)),
        roles=roles,
        grants=grants,
        session_id=session.id,
        device_id=session.device_id,
        device_kind=session.device.kind,
        session_created_at=session.created_at,
        session_expires_at=session.absolute_expires_at,
        idle_timeout_seconds=session.idle_timeout_seconds,
        last_seen_at=session.last_seen_at,
        correlation_id=correlation_id,
    )
