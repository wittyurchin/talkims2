"""Contract between `identity` and the (future) authenticated LiveKit worker.

Blueprint sections 3 and 4. Nothing here touches LiveKit; the voice endpoint and the
worker adopt it in the integration step. Full description:
docs/architecture/identity-session-contract.md

1. api, when minting a room token for a signed-in employee:
       ref = issue_session_reference(db, settings, ctx, room_name=…)
   and puts `ref.reference` in the agent dispatch metadata (signed into the room token,
   so the client cannot alter it). Single use, expires in ~60 s.
2. worker entrypoint → POST /internal/identity/session-references/exchange
   (worker service token) → session credential + context snapshot, kept in `userdata`.
3. worker / gateway → POST /internal/identity/session-credentials/introspect
   → still active? (fails as soon as the auth session ends: logout, switch, expiry,
   PIN reset, deactivation, admin revoke).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from talkims.audit import service as audit
from talkims.identity.context import RequestContext, build_context
from talkims.identity.credentials import new_token, token_digest
from talkims.identity.errors import SessionInvalidError
from talkims.identity.models import AuthSession, WorkerSessionGrant
from talkims.identity.sessions import dead_reason, end_session, record_activity
from talkims.identity.settings import IdentitySettings
from talkims.platform.database import utcnow

CONTRACT_VERSION = 1


@dataclass(frozen=True)
class SessionReference:
    reference: str
    expires_at: datetime


def issue_session_reference(
    db: Session, settings: IdentitySettings, ctx: RequestContext, *, room_name: str | None
) -> SessionReference:
    """Create a single-use reference to the caller's session for agent dispatch metadata."""
    now = utcnow()
    reference = new_token("session_reference")
    expires = now + timedelta(seconds=settings.talkims_session_reference_ttl_seconds)
    db.add(
        WorkerSessionGrant(
            tenant_id=ctx.tenant_id,
            session_id=ctx.session_id,
            room_name=room_name,
            reference_digest=token_digest(reference),
            reference_expires_at=expires,
        )
    )
    db.flush()
    return SessionReference(reference, expires)


@dataclass(frozen=True)
class WorkerSession:
    credential: str
    context: RequestContext


def exchange_session_reference(
    db: Session, reference: str, *, room_name: str | None
) -> WorkerSession:
    now = utcnow()
    grant = db.execute(
        select(WorkerSessionGrant)
        .where(WorkerSessionGrant.reference_digest == token_digest(reference))
        .with_for_update(of=WorkerSessionGrant)
    ).scalar_one_or_none()
    if grant is None:
        raise SessionInvalidError("unknown_reference")

    def reject(reason: str) -> SessionInvalidError:
        audit.record(
            db,
            "worker.reference_exchange",
            reason,
            tenant_id=grant.tenant_id,
            session_id=grant.session_id,
        )
        db.commit()
        return SessionInvalidError(reason)

    if grant.exchanged_at is not None:
        # A reference is single use; a second exchange means it leaked. Kill the grant.
        grant.revoked_at = grant.revoked_at or now
        raise reject("reference_replayed")
    if grant.revoked_at is not None:
        raise reject("reference_revoked")
    if grant.reference_expires_at <= now:
        raise reject("reference_expired")
    if grant.room_name is not None and room_name != grant.room_name:
        raise reject("room_mismatch")
    session: AuthSession = grant.session
    reason = dead_reason(db, session, now)
    if reason is not None:
        if session.ended_at is None:
            end_session(db, session, reason)
        raise reject(f"session_{reason}")

    credential = new_token("worker_credential")
    grant.exchanged_at = now
    grant.credential_digest = token_digest(credential)
    audit.record(
        db,
        "worker.reference_exchange",
        "ok",
        tenant_id=grant.tenant_id,
        actor_employee_id=session.employee_id,
        session_id=session.id,
    )
    ctx = build_context(db, session)
    db.commit()
    return WorkerSession(credential, ctx)


def resolve_worker_credential(
    db: Session, credential: str, *, record_activity_now: bool = False
) -> RequestContext:
    """Validate a worker session credential and rebuild the context from the store.

    The future execution gateway calls this (in-process) on every tool call.
    """
    grant = db.execute(
        select(WorkerSessionGrant).where(
            WorkerSessionGrant.credential_digest == token_digest(credential)
        )
    ).scalar_one_or_none()
    if grant is None:
        raise SessionInvalidError("unknown_credential")
    if grant.revoked_at is not None:
        raise SessionInvalidError("credential_revoked")
    session = grant.session
    now = utcnow()
    reason = dead_reason(db, session, now)
    if reason is not None:
        if session.ended_at is None:
            end_session(db, session, reason)
            db.commit()
        raise SessionInvalidError(f"session_{reason}")
    if record_activity_now:
        record_activity(session, now)
        db.commit()
    return build_context(db, session)


def context_snapshot(ctx: RequestContext) -> dict[str, Any]:
    """What the worker keeps in `userdata` next to the credential. No secrets.

    Used to build the agent's greeting and the permission-filtered transfer tools. It is
    a convenience copy: the gateway re-resolves the context on every call.
    """
    return {
        "contract_version": CONTRACT_VERSION,
        "organisation": {"id": str(ctx.tenant_id), "name": ctx.organisation_name},
        "employee": {
            "id": str(ctx.employee_id),
            "code": ctx.employee_code,
            "display_name": ctx.display_name,
            "locale": ctx.locale,
        },
        "home_site": _site(ctx.home_site),
        "sites": [_site(s) for s in ctx.sites],
        "roles": [{"key": r.key, "name": r.name, "site": _site(r.site)} for r in ctx.roles],
        "permissions": sorted({f"{g.permission}[{g.scope}]" for g in ctx.grants}),
        "entitled_specialists": list(ctx.entitled_specialists),
        "session": {
            "id": str(ctx.session_id),
            "device_kind": ctx.device_kind,
            "expires_at": ctx.session_expires_at.isoformat(),
            "idle_timeout_seconds": ctx.idle_timeout_seconds,
        },
    }


def _site(s: Any) -> dict[str, str] | None:
    return {"id": str(s.id), "code": s.code, "name": s.name} if s else None
