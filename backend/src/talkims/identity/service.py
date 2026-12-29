"""PIN sign-in, sessions and permissions. Plaintext PINs are never stored or logged."""

import hashlib
import secrets
import uuid
from datetime import timedelta

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from talkims.models.identity import AuthSession, Employee
from talkims.platform.database import utcnow

# Permissions per role key. Checked here in backend code, never by the LLM.
PERMISSIONS: dict[str, set[str]] = {
    "admin": {
        "identity.pin.reset",
        "people.manage",
        "setup.manage",
        "inventory.access",
        "hr.access",
        "accounts.access",
        "manuals.manage",
    },
    "site_supervisor": {"inventory.access", "hr.access", "manuals.manage"},
    "site_engineer": {"inventory.access", "hr.access"},
    "accounts_executive": {"accounts.access", "hr.access"},
}
MAX_ATTEMPTS = 5
LOCKOUT = timedelta(minutes=15)
ACCESS_TTL = timedelta(minutes=15)
SESSION_TTL = timedelta(hours=12)

_hasher = PasswordHasher()  # Argon2id, RFC 9106 defaults


class AuthError(Exception):
    def __init__(self, status: int, code: str, message: str, **extra) -> None:
        super().__init__(message)
        self.status, self.detail = status, {"code": code, "message": message, **extra}


class Identity(BaseModel):
    """The authenticated context: what the voice worker and future tools act on."""

    session_id: uuid.UUID
    tenant_id: uuid.UUID
    organisation: str
    employee_id: uuid.UUID
    employee_code: str
    name: str
    site: str | None
    roles: list[str]
    permissions: list[str]


class Tokens(BaseModel):
    access_token: str
    refresh_token: str
    identity: Identity


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def hash_pin(pin: str) -> str:
    if len(pin) != 6 or not pin.isdigit():
        raise AuthError(422, "invalid_pin_format", "PIN must be exactly 6 digits.")
    return _hasher.hash(pin)


def identity_of(s: AuthSession) -> Identity:
    e = s.employee
    return Identity(
        session_id=s.id,
        tenant_id=e.tenant_id,
        organisation=e.organisation.name,
        employee_id=e.id,
        employee_code=e.code,
        name=e.name,
        site=e.site.name if e.site else None,
        roles=sorted(r.name for r in e.roles),
        permissions=sorted({p for r in e.roles for p in PERMISSIONS.get(r.key, ())}),
    )


def _issue(db: Session, s: AuthSession) -> Tokens:
    access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    s.access_hash, s.refresh_hash = _digest(access), _digest(refresh)
    s.access_expires_at = min(utcnow() + ACCESS_TTL, s.expires_at)
    db.commit()
    return Tokens(access_token=access, refresh_token=refresh, identity=identity_of(s))


def login(db: Session, employee_id: uuid.UUID, pin: str, device_id: str) -> Tokens:
    e = db.scalar(select(Employee).where(Employee.id == employee_id).with_for_update(of=Employee))
    if e is None or not e.active or e.pin_hash is None:
        raise AuthError(403, "employee_unavailable", "This employee cannot sign in.")
    now = utcnow()
    if e.locked_until and e.locked_until <= now:
        e.locked_until = None  # lock expired
    if e.locked_until is None:
        try:
            _hasher.verify(e.pin_hash, pin)
        except VerificationError:
            e.failed_attempts += 1
            if e.failed_attempts >= MAX_ATTEMPTS:
                e.failed_attempts, e.locked_until = 0, now + LOCKOUT
            db.commit()
            if e.locked_until is None:
                left = MAX_ATTEMPTS - e.failed_attempts
                raise AuthError(401, "wrong_pin", "Wrong PIN.", attempts_left=left) from None
    if e.locked_until is not None:
        until = e.locked_until.isoformat()
        raise AuthError(423, "locked", "Too many wrong PINs.", locked_until=until)

    e.failed_attempts, e.locked_until = 0, None
    # One employee per device: signing in here signs out whoever was signed in (switch user).
    db.execute(
        update(AuthSession)
        .where(AuthSession.device_id == device_id, AuthSession.ended_at.is_(None))
        .values(ended_at=now)
    )
    s = AuthSession(tenant_id=e.tenant_id, employee=e, device_id=device_id)
    s.expires_at = now + SESSION_TTL
    db.add(s)
    return _issue(db, s)


def _live(db: Session, column, token: str | None) -> AuthSession:
    s = db.scalar(select(AuthSession).where(column == _digest(token or "")))
    if s is None or s.ended_at or s.expires_at <= utcnow() or not s.employee.active:
        raise AuthError(401, "signed_out", "You are signed out.")
    return s


def authenticate(db: Session, access_token: str | None) -> AuthSession:
    s = _live(db, AuthSession.access_hash, access_token)
    if s.access_expires_at <= utcnow():
        raise AuthError(401, "token_expired", "Access token expired; refresh it.")
    return s


def refresh(db: Session, refresh_token: str | None) -> Tokens:
    return _issue(db, _live(db, AuthSession.refresh_hash, refresh_token))


def logout(db: Session, s: AuthSession) -> None:
    s.ended_at = utcnow()
    db.commit()


def require(identity: Identity, permission: str) -> None:
    if permission not in identity.permissions:
        raise AuthError(403, "forbidden", "You don't have permission to do that.")


def reset_pin(db: Session, admin: Identity, employee_id: uuid.UUID, new_pin: str) -> None:
    require(admin, "identity.pin.reset")
    e = db.get(Employee, employee_id)
    if e is None or e.tenant_id != admin.tenant_id:
        raise AuthError(404, "not_found", "No such employee.")
    e.pin_hash, e.pin, e.failed_attempts, e.locked_until = hash_pin(new_pin), new_pin, 0, None
    db.execute(
        update(AuthSession)
        .where(AuthSession.employee_id == e.id, AuthSession.ended_at.is_(None))
        .values(ended_at=utcnow())
    )
    db.commit()
