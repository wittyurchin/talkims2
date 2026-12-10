"""Unit tests: permission decisions in the policy engine."""

import uuid
from dataclasses import dataclass

import pytest

from talkims.policy import (
    CATALOGUE,
    Grant,
    Scope,
    Target,
    UnknownPermissionError,
    authorize,
    covered_site_ids,
)

TENANT, OTHER_TENANT = uuid.uuid4(), uuid.uuid4()
ME, COLLEAGUE = uuid.uuid4(), uuid.uuid4()
PUNE, CHAKAN = uuid.uuid4(), uuid.uuid4()


@dataclass(frozen=True)
class Subject:
    grants: tuple[Grant, ...]
    tenant_id: uuid.UUID = TENANT
    employee_id: uuid.UUID = ME


def subject(*grants: Grant) -> Subject:
    return Subject(grants=grants)


def test_not_granted():
    d = authorize(subject(), "identity.pin.reset", Target(TENANT, COLLEAGUE, PUNE))
    assert (d.allowed, d.reason) == (False, "not_granted")


def test_all_scope_covers_any_target_in_tenant():
    s = subject(Grant("identity.pin.reset", Scope.ALL))
    assert authorize(s, "identity.pin.reset", Target(TENANT, COLLEAGUE, CHAKAN)).allowed
    assert authorize(s, "identity.pin.reset", Target(TENANT, COLLEAGUE, None)).allowed


def test_site_scope_covers_only_granted_sites():
    s = subject(Grant("identity.pin.reset", Scope.SITE, frozenset({PUNE})))
    assert authorize(s, "identity.pin.reset", Target(TENANT, COLLEAGUE, PUNE)).allowed
    d = authorize(s, "identity.pin.reset", Target(TENANT, COLLEAGUE, CHAKAN))
    assert (d.allowed, d.reason) == (False, "out_of_scope")
    # A target without a site is organisation-wide: site scope is not enough.
    assert not authorize(s, "identity.pin.reset", Target(TENANT, COLLEAGUE, None)).allowed


def test_self_scope_covers_only_the_subject():
    s = subject(Grant("hr.leave.read", Scope.SELF))
    assert authorize(s, "hr.leave.read", Target(TENANT, ME)).allowed
    assert not authorize(s, "hr.leave.read", Target(TENANT, COLLEAGUE)).allowed


def test_widest_grant_wins():
    s = subject(
        Grant("hr.leave.read", Scope.SELF),
        Grant("hr.leave.read", Scope.ALL),
    )
    d = authorize(s, "hr.leave.read", Target(TENANT, COLLEAGUE))
    assert d.allowed and d.scope == Scope.ALL


def test_cross_tenant_target_is_always_denied():
    s = subject(Grant("identity.pin.reset", Scope.ALL))
    d = authorize(s, "identity.pin.reset", Target(OTHER_TENANT, COLLEAGUE, PUNE))
    assert (d.allowed, d.reason) == (False, "cross_tenant")


def test_unknown_permission_raises_instead_of_denying():
    with pytest.raises(UnknownPermissionError):
        authorize(subject(), "inventory.stock.raed")


def test_capability_check_without_target():
    s = subject(Grant("identity.directory.read", Scope.SITE, frozenset({PUNE})))
    d = authorize(s, "identity.directory.read")
    assert d.allowed and d.scope == Scope.SITE
    assert not authorize(s, "identity.pin.reset").allowed


def test_covered_sites_for_list_filtering():
    s = subject(
        Grant("identity.directory.read", Scope.SITE, frozenset({PUNE})),
        Grant("identity.directory.read", Scope.SITE, frozenset({CHAKAN})),
    )
    assert covered_site_ids(s, "identity.directory.read") == {PUNE, CHAKAN}
    assert (
        covered_site_ids(
            subject(Grant("identity.directory.read", Scope.ALL)), "identity.directory.read"
        )
        is None
    )
    assert covered_site_ids(subject(), "identity.directory.read") == frozenset()


def test_catalogue_scopes_are_declared():
    for pdef in CATALOGUE.values():
        assert pdef.scopes, pdef.key
        assert pdef.key.count(".") >= 1
