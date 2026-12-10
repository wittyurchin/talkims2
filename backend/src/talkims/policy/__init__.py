"""policy: permission catalogue, role → permission mappings, and authorisation decisions.

Public interface for other modules:

    authorize(subject, permission, target) -> Decision     pure decision
    enforce(db, subject, permission, target)               decision + audit; raises on deny
    covered_site_ids(subject, permission)                  for filtering list queries
"""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from talkims.audit import service as audit
from talkims.policy.catalogue import CATALOGUE, Scope, UnknownPermissionError
from talkims.policy.engine import (
    Decision,
    Grant,
    RoleBinding,
    Subject,
    Target,
    authorize,
    covered_site_ids,
    load_grants,
)


class PermissionDeniedError(Exception):
    def __init__(self, decision: Decision) -> None:
        super().__init__(f"{decision.permission}: {decision.reason}")
        self.decision = decision


def enforce(
    db: Session,
    subject: Subject,
    permission: str,
    target: Target | None = None,
    *,
    session_id: uuid.UUID | None = None,
) -> Decision:
    """Authorise or raise PermissionDeniedError. Denials are audited and committed."""
    decision = authorize(subject, permission, target)
    if not decision.allowed:
        audit.record(
            db,
            "permission.denied",
            decision.reason,
            tenant_id=subject.tenant_id,
            actor_employee_id=subject.employee_id,
            subject_employee_id=target.employee_id if target else None,
            session_id=session_id,
            permission=permission,
            target_site_id=target.site_id if target else None,
        )
        db.commit()
        raise PermissionDeniedError(decision)
    return decision


__all__ = [
    "CATALOGUE",
    "Decision",
    "Grant",
    "PermissionDeniedError",
    "RoleBinding",
    "Scope",
    "Subject",
    "Target",
    "UnknownPermissionError",
    "authorize",
    "covered_site_ids",
    "enforce",
    "load_grants",
]
