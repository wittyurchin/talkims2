"""Write audit events. Never put secrets in `details`."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from talkims.audit.models import AuditEvent

# Keys that would indicate a secret is being written to the audit log.
_FORBIDDEN_KEYS = frozenset(
    {
        "pin",
        "new_pin",
        "current_pin",
        "code",
        "setup_code",
        "registration_code",
        "token",
        "access_token",
        "refresh_token",
        "device_secret",
        "session_reference",
        "session_credential",
        "secret",
        "password",
    }
)


def record(
    db: Session,
    event_type: str,
    outcome: str,
    *,
    tenant_id: uuid.UUID | None = None,
    actor_employee_id: uuid.UUID | None = None,
    subject_employee_id: uuid.UUID | None = None,
    device_id: uuid.UUID | None = None,
    session_id: uuid.UUID | None = None,
    **details: Any,
) -> None:
    """Add an audit event to the current transaction (the caller commits)."""
    leaked = _FORBIDDEN_KEYS.intersection(k.lower() for k in details)
    if leaked:
        raise ValueError(f"refusing to audit secret-bearing fields: {sorted(leaked)}")
    db.add(
        AuditEvent(
            tenant_id=tenant_id,
            event_type=event_type,
            outcome=outcome,
            actor_employee_id=actor_employee_id,
            subject_employee_id=subject_employee_id,
            device_id=device_id,
            session_id=session_id,
            details={k: _jsonable(v) for k, v in details.items()},
        )
    )


def _jsonable(v: Any) -> Any:
    if isinstance(v, uuid.UUID):
        return str(v)
    return v
