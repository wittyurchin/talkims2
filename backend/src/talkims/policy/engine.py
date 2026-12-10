"""Authorisation decisions, made in trusted backend code only.

The inputs are a subject built server-side by `identity` from a session (never from
LLM or client arguments), a permission from the catalogue, and the target resource's
tenant/site/employee as loaded by the backend. There is no path that skips this.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from talkims.policy.catalogue import CATALOGUE, Scope, get_permission
from talkims.policy.models import RolePermission

logger = logging.getLogger("talkims.policy")


@dataclass(frozen=True)
class Grant:
    """`permission` at `scope`. For SITE scope, `site_ids` lists the covered sites."""

    permission: str
    scope: Scope
    site_ids: frozenset[uuid.UUID] = field(default_factory=frozenset)


class Subject(Protocol):
    @property
    def tenant_id(self) -> uuid.UUID: ...
    @property
    def employee_id(self) -> uuid.UUID: ...
    @property
    def grants(self) -> tuple[Grant, ...]: ...


@dataclass(frozen=True)
class Target:
    """The resource being acted on, as loaded by the backend."""

    tenant_id: uuid.UUID
    employee_id: uuid.UUID | None = None
    site_id: uuid.UUID | None = None


@dataclass(frozen=True)
class Decision:
    allowed: bool
    permission: str
    reason: str
    scope: Scope | None = None


def authorize(subject: Subject, permission: str, target: Target | None = None) -> Decision:
    """Decide whether `subject` may use `permission` on `target`.

    With `target=None` this is a capability check ("holds the permission at any
    scope"); callers that list resources must then filter with `covered_site_ids()`.
    """
    pdef = get_permission(permission)  # raises on typos: never a silent deny
    if target is not None and target.tenant_id != subject.tenant_id:
        return Decision(False, permission, "cross_tenant")

    grants = [g for g in subject.grants if g.permission == pdef.key]
    if not grants:
        return Decision(False, permission, "not_granted")
    if target is None:
        widest = max((g.scope for g in grants), key=_SCOPE_ORDER.index)
        return Decision(True, permission, "granted", widest)

    for g in sorted(grants, key=lambda g: _SCOPE_ORDER.index(g.scope), reverse=True):
        if g.scope == Scope.ALL:
            return Decision(True, permission, "granted", g.scope)
        if g.scope == Scope.SITE and target.site_id is not None and target.site_id in g.site_ids:
            return Decision(True, permission, "granted", g.scope)
        if g.scope == Scope.SELF and target.employee_id == subject.employee_id:
            return Decision(True, permission, "granted", g.scope)
    return Decision(False, permission, "out_of_scope")


_SCOPE_ORDER = [Scope.SELF, Scope.SITE, Scope.ALL]


def covered_site_ids(subject: Subject, permission: str) -> frozenset[uuid.UUID] | None:
    """Sites the subject may act on for `permission`. None means all sites."""
    get_permission(permission)
    sites: set[uuid.UUID] = set()
    for g in subject.grants:
        if g.permission != permission:
            continue
        if g.scope == Scope.ALL:
            return None
        if g.scope == Scope.SITE:
            sites |= g.site_ids
    return frozenset(sites)


@dataclass(frozen=True)
class RoleBinding:
    """A role held by the employee: organisation-wide (site_id None) or at one site."""

    role_id: uuid.UUID
    site_id: uuid.UUID | None


def load_grants(
    db: Session,
    tenant_id: uuid.UUID,
    bindings: Iterable[RoleBinding],
    home_site_id: uuid.UUID | None,
) -> tuple[Grant, ...]:
    """Resolve the employee's role bindings to grants.

    SITE-scoped permissions cover the assignment's site, or the employee's home site
    for organisation-wide assignments.
    """
    bindings = list(bindings)
    if not bindings:
        return ()
    rows = db.execute(
        select(RolePermission.role_id, RolePermission.permission, RolePermission.scope).where(
            RolePermission.tenant_id == tenant_id,
            RolePermission.role_id.in_({b.role_id for b in bindings}),
        )
    ).all()
    by_role: dict[uuid.UUID, list[tuple[str, Scope]]] = {}
    for role_id, perm, scope in rows:
        pdef = CATALOGUE.get(perm)
        if pdef is None or Scope(scope) not in pdef.scopes:
            logger.warning("ignoring unknown permission or scope %s[%s] on role", perm, scope)
            continue
        by_role.setdefault(role_id, []).append((perm, Scope(scope)))

    merged: dict[tuple[str, Scope], set[uuid.UUID]] = {}
    for b in bindings:
        for perm, scope in by_role.get(b.role_id, []):
            sites = merged.setdefault((perm, scope), set())
            if scope == Scope.SITE:
                site = b.site_id or home_site_id
                if site is not None:
                    sites.add(site)
    return tuple(
        Grant(perm, scope, frozenset(sites))
        for (perm, scope), sites in sorted(merged.items(), key=lambda kv: (kv[0][0], kv[0][1]))
    )
