"""Permission catalogue: the permissions TalkIMS code can check, and their valid scopes.

Permissions are defined in code (reviewed, versioned). Which roles hold them is tenant
data (`role_permissions`). Only the identity administration permissions are enforced by
endpoints today; the business entries exist so roles can be configured ahead of the
specialists, and so `authorize()` rejects typos instead of silently denying.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Scope(StrEnum):
    SELF = "self"  # the target employee is the signed-in employee
    SITE = "site"  # the target belongs to a site the grant covers
    ALL = "all"  # anything in the tenant


@dataclass(frozen=True)
class PermissionDef:
    key: str
    description: str
    scopes: frozenset[Scope]


def _p(key: str, description: str, *scopes: Scope) -> PermissionDef:
    return PermissionDef(key, description, frozenset(scopes))


_DEFS = [
    # Identity administration (enforced by identity endpoints).
    _p("identity.directory.read", "List employees with roles and status", Scope.SITE, Scope.ALL),
    _p("identity.employee.manage", "Activate or deactivate employees", Scope.SITE, Scope.ALL),
    _p("identity.pin.reset", "Reset an employee's PIN", Scope.SITE, Scope.ALL),
    _p("identity.device.register", "Issue device registration codes", Scope.SITE, Scope.ALL),
    _p("identity.session.revoke", "Sign an employee out everywhere", Scope.SITE, Scope.ALL),
    # Specialist entry permissions (blueprint section 5: which handoffs exist).
    _p("inventory.access", "Use the Inventory specialist", Scope.ALL),
    _p("hr.access", "Use the HR specialist", Scope.ALL),
    _p("accounts.access", "Use the Accounts specialist", Scope.ALL),
    # Examples of business permissions from blueprint section 6.2 (not enforced yet).
    _p("inventory.stock.read", "Read stock levels", Scope.SITE, Scope.ALL),
    _p("hr.leave.read", "Read leave balances and requests", Scope.SELF, Scope.ALL),
]

CATALOGUE: dict[str, PermissionDef] = {d.key: d for d in _DEFS}


class UnknownPermissionError(KeyError):
    pass


def get_permission(key: str) -> PermissionDef:
    try:
        return CATALOGUE[key]
    except KeyError:
        raise UnknownPermissionError(key) from None
