"""Authenticated sessions: creation, resolution, refresh rotation, expiry, revocation.

All session state is in PostgreSQL, so an api restart (or a second api process) sees
the same sessions. Tokens are opaque random values; only SHA-256 digests are stored.

Lifetimes, per device kind (identity settings):
- access token: short TTL, rotated on refresh;
- idle timeout: measured from the last *activity* (sign-in, explicit activity ping,
  worker activity). Passive reads (`GET /session`, refresh) do not extend it;
- absolute limit: the session ends regardless of activity.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from talkims.audit import service as audit
from talkims.identity.context import RequestContext, build_context
from talkims.identity.credentials import new_token, token_digest
from talkims.identity.errors import SessionInvalidError
from talkims.identity.models import (
    AuthSession,
    Device,
    DeviceKind,
    Employee,
    Organisation,
    SessionEndReason,
    WorkerSessionGrant,
)
from talkims.identity.settings import IdentitySettings
from talkims.platform.database import utcnow

ACTIVITY_RESOLUTION = timedelta(seconds=15)


@dataclass(frozen=True)
class IssuedSession:
    session: AuthSession
    access_token: str
    refresh_token: str
    access_expires_at: datetime


def _lifetimes(settings: IdentitySettings, kind: str) -> tuple[int, int]:
    if kind == DeviceKind.SHARED:
        return (
            settings.talkims_shared_idle_timeout_seconds,
            settings.talkims_shared_absolute_timeout_seconds,
        )
    return (
        settings.talkims_personal_idle_timeout_seconds,
        settings.talkims_personal_absolute_timeout_seconds,
    )


def create_session(
    db: Session, settings: IdentitySettings, employee: Employee, device: Device
) -> IssuedSession:
    """Start a session. Any other live session on this device ends (switch user)."""
    now = utcnow()
    for previous in db.scalars(
        select(AuthSession)
        .where(AuthSession.device_id == device.id, AuthSession.ended_at.is_(None))
        .with_for_update(of=AuthSession)
    ):
        end_session(db, previous, SessionEndReason.SWITCHED)

    idle, absolute = _lifetimes(settings, device.kind)
    access, refresh = new_token("access"), new_token("refresh")
    access_expires = min(
        now + timedelta(seconds=settings.talkims_access_token_ttl_seconds),
        now + timedelta(seconds=absolute),
    )
    session = AuthSession(
        tenant_id=employee.tenant_id,
        employee_id=employee.id,
        device_id=device.id,
        created_at=now,
        last_seen_at=now,
        idle_timeout_seconds=idle,
        absolute_expires_at=now + timedelta(seconds=absolute),
        access_digest=token_digest(access),
        access_expires_at=access_expires,
        refresh_digest=token_digest(refresh),
    )
    db.add(session)
    db.flush()
    audit.record(
        db,
        "session.created",
        "ok",
        tenant_id=employee.tenant_id,
        actor_employee_id=employee.id,
        device_id=device.id,
        session_id=session.id,
        device_kind=device.kind,
    )
    return IssuedSession(session, access, refresh, access_expires)


def end_session(db: Session, session: AuthSession, reason: SessionEndReason) -> None:
    if session.ended_at is not None:
        return
    now = utcnow()
    session.ended_at = now
    session.end_reason = reason
    db.execute(
        update(WorkerSessionGrant)
        .where(WorkerSessionGrant.session_id == session.id, WorkerSessionGrant.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    audit.record(
        db,
        "session.ended",
        str(reason),
        tenant_id=session.tenant_id,
        actor_employee_id=session.employee_id,
        device_id=session.device_id,
        session_id=session.id,
    )


def revoke_employee_sessions(
    db: Session, tenant_id: uuid.UUID, employee_id: uuid.UUID, reason: SessionEndReason
) -> int:
    sessions = db.scalars(
        select(AuthSession)
        .where(
            AuthSession.tenant_id == tenant_id,
            AuthSession.employee_id == employee_id,
            AuthSession.ended_at.is_(None),
        )
        .with_for_update(of=AuthSession)
    ).all()
    for s in sessions:
        end_session(db, s, reason)
    return len(sessions)


def dead_reason(db: Session, session: AuthSession, now: datetime) -> SessionEndReason | None:
    """Why this session can no longer be used, or None if it is alive."""
    if session.ended_at is not None:
        return SessionEndReason(session.end_reason or SessionEndReason.EXPIRED)
    if now >= session.absolute_expires_at:
        return SessionEndReason.EXPIRED
    if now >= session.last_seen_at + timedelta(seconds=session.idle_timeout_seconds):
        return SessionEndReason.IDLE
    if not session.employee.is_active:
        return SessionEndReason.EMPLOYEE_INACTIVE
    if session.device.revoked_at is not None:
        return SessionEndReason.DEVICE_REVOKED
    org = db.get(Organisation, session.tenant_id)
    if org is None or not org.is_active:
        return SessionEndReason.ADMIN_REVOKED
    return None


def _ensure_alive(db: Session, session: AuthSession, now: datetime) -> None:
    reason = dead_reason(db, session, now)
    if reason is None:
        return
    if session.ended_at is None:
        end_session(db, session, reason)  # record the lazy expiry once
        db.commit()
    raise SessionInvalidError(str(reason))


def record_activity(session: AuthSession, now: datetime | None = None) -> None:
    now = now or utcnow()
    if now - session.last_seen_at >= ACTIVITY_RESOLUTION:
        session.last_seen_at = now


def resolve_access_token(
    db: Session,
    token: str | None,
    *,
    device: Device,
    touch: bool,
    correlation_id: str | None = None,
) -> tuple[AuthSession, RequestContext]:
    """Validate a browser access token for this device and build the context."""
    if not token:
        raise SessionInvalidError("missing_token")
    session = db.execute(
        select(AuthSession).where(AuthSession.access_digest == token_digest(token))
    ).scalar_one_or_none()
    if session is None:
        raise SessionInvalidError("unknown_token")
    if session.device_id != device.id:
        raise SessionInvalidError("device_mismatch")
    now = utcnow()
    _ensure_alive(db, session, now)
    if now >= session.access_expires_at:
        raise SessionInvalidError("access_token_expired")
    if touch:
        record_activity(session, now)
    return session, build_context(db, session, correlation_id=correlation_id)


def refresh_session(
    db: Session, settings: IdentitySettings, refresh_token: str | None, *, device: Device
) -> IssuedSession:
    """Rotate the access and refresh tokens. Replaying an old refresh token ends the session."""
    if not refresh_token:
        raise SessionInvalidError("missing_refresh_token")
    digest = token_digest(refresh_token)
    session = db.execute(
        select(AuthSession)
        .where(
            or_(AuthSession.refresh_digest == digest, AuthSession.previous_refresh_digest == digest)
        )
        .with_for_update(of=AuthSession)
    ).scalar_one_or_none()
    if session is None:
        raise SessionInvalidError("unknown_refresh_token")
    if session.device_id != device.id:
        raise SessionInvalidError("device_mismatch")
    if session.refresh_digest != digest:
        # A rotated-out refresh token came back: it was copied. End the session.
        if session.ended_at is None:
            end_session(db, session, SessionEndReason.REFRESH_REUSE)
            db.commit()
        raise SessionInvalidError(str(SessionEndReason.REFRESH_REUSE))

    now = utcnow()
    _ensure_alive(db, session, now)
    access, refresh = new_token("access"), new_token("refresh")
    session.access_digest = token_digest(access)
    session.access_expires_at = min(
        now + timedelta(seconds=settings.talkims_access_token_ttl_seconds),
        session.absolute_expires_at,
    )
    session.previous_refresh_digest = digest
    session.refresh_digest = token_digest(refresh)
    session.refreshed_at = now
    db.commit()
    return IssuedSession(session, access, refresh, session.access_expires_at)


def find_session_for_logout(
    db: Session, *, device: Device, access_token: str | None, refresh_token: str | None
) -> AuthSession | None:
    """Logout must work with an expired access token, so either token identifies it."""
    clauses = []
    if access_token:
        clauses.append(AuthSession.access_digest == token_digest(access_token))
    if refresh_token:
        clauses.append(AuthSession.refresh_digest == token_digest(refresh_token))
    if not clauses:
        return None
    return db.execute(
        select(AuthSession)
        .where(or_(*clauses), AuthSession.device_id == device.id)
        .with_for_update(of=AuthSession)
    ).scalar_one_or_none()
