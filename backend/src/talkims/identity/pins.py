"""PIN authentication: sign-in, first-time PIN setup, failed attempts, lockout, reset.

Lockout is counted per employee and per device, persisted, and progressive: each
consecutive lockout doubles the lock duration (capped at 24 h) until a successful
sign-in. Row locks (SELECT … FOR UPDATE, device then employee credential) make the
counters exact under concurrent attempts.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import NoReturn

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from talkims.audit import service as audit
from talkims.identity.credentials import (
    PinHash,
    PinHasher,
    WeakPinError,
    code_digest,
    is_well_formed_pin,
    new_one_time_code,
)
from talkims.identity.errors import (
    DeviceLockedError,
    EmployeeLockedError,
    EmployeeUnavailableError,
    InvalidCodeError,
    InvalidPinError,
    PinNotSetError,
    WeakPinRejectedError,
)
from talkims.identity.models import (
    Device,
    Employee,
    PinCredential,
    PinSetupCode,
    SessionEndReason,
)
from talkims.identity.sessions import IssuedSession, create_session, revoke_employee_sessions
from talkims.identity.settings import IdentitySettings
from talkims.platform.database import utcnow

MAX_LOCK = timedelta(hours=24)


@dataclass(frozen=True)
class PinSetupGrant:
    code: str  # plaintext, returned once to the administrator
    expires_at: datetime


def _lock_duration(base_seconds: int, lockout_count: int) -> timedelta:
    return min(timedelta(seconds=base_seconds) * (2 ** max(lockout_count - 1, 0)), MAX_LOCK)


class PinService:
    def __init__(self, settings: IdentitySettings, hasher: PinHasher) -> None:
        self.settings = settings
        self.hasher = hasher

    # --- shared steps -------------------------------------------------------------------

    def _lock_rows(
        self, db: Session, device: Device, employee_id: uuid.UUID
    ) -> tuple[Device, Employee | None, PinCredential | None]:
        device = db.execute(
            select(Device).where(Device.id == device.id).with_for_update()
        ).scalar_one()
        employee = db.execute(
            select(Employee).where(
                Employee.id == employee_id, Employee.tenant_id == device.tenant_id
            )
        ).scalar_one_or_none()
        cred = None
        if employee is not None:
            cred = db.execute(
                select(PinCredential)
                .where(PinCredential.employee_id == employee.id)
                .with_for_update()
            ).scalar_one_or_none()
            if cred is None:
                cred = PinCredential(employee_id=employee.id, tenant_id=employee.tenant_id)
                db.add(cred)
                db.flush()
        return device, employee, cred

    def _check_locks(
        self, db: Session, device: Device, cred: PinCredential | None, now: datetime
    ) -> None:
        if device.locked_until and device.locked_until > now:
            raise DeviceLockedError(locked_until=device.locked_until)
        if cred and cred.locked_until and cred.locked_until > now:
            raise EmployeeLockedError(locked_until=cred.locked_until)

    def _register_failure(
        self,
        db: Session,
        device: Device,
        employee: Employee | None,
        cred: PinCredential | None,
        now: datetime,
        event: str,
    ) -> NoReturn:
        """Count a failed attempt, commit it, and raise the error to show the user."""
        s = self.settings
        device.failed_pin_attempts += 1
        device_locked = device.failed_pin_attempts >= s.talkims_device_max_failed_attempts
        if device_locked:
            device.failed_pin_attempts = 0
            device.locked_until = now + timedelta(seconds=s.talkims_device_lockout_seconds)

        remaining: int | None = None
        employee_locked = False
        if cred is not None:
            cred.failed_attempts += 1
            cred.last_failed_at = now
            if cred.failed_attempts >= s.talkims_pin_max_attempts:
                cred.failed_attempts = 0
                cred.lockout_count += 1
                cred.locked_until = now + _lock_duration(
                    s.talkims_pin_lockout_seconds, cred.lockout_count
                )
                employee_locked = True
            else:
                remaining = s.talkims_pin_max_attempts - cred.failed_attempts

        outcome = "locked" if employee_locked else "device_locked" if device_locked else "failed"
        audit.record(
            db,
            event,
            outcome,
            tenant_id=device.tenant_id,
            subject_employee_id=employee.id if employee else None,
            device_id=device.id,
            attempts_remaining=remaining,
        )
        db.commit()
        if employee_locked:
            raise EmployeeLockedError(locked_until=cred.locked_until)  # type: ignore[union-attr]
        if device_locked:
            raise DeviceLockedError(locked_until=device.locked_until)
        if event == "pin.setup":
            raise InvalidCodeError(attempts_remaining=remaining)
        raise InvalidPinError(attempts_remaining=remaining)

    def _register_success(self, device: Device, cred: PinCredential) -> None:
        device.failed_pin_attempts = 0
        device.locked_until = None
        cred.failed_attempts = 0
        cred.lockout_count = 0
        cred.locked_until = None

    # --- sign-in ------------------------------------------------------------------------

    def login(self, db: Session, device: Device, employee_id: uuid.UUID, pin: str) -> IssuedSession:
        now = utcnow()
        device, employee, cred = self._lock_rows(db, device, employee_id)
        self._check_locks(db, device, cred, now)

        if employee is None or not employee.is_active or cred is None:
            self.hasher.verify_dummy(pin)  # same cost as a real check
            if employee is not None and not employee.is_active:
                audit.record(
                    db,
                    "auth.login",
                    "employee_inactive",
                    tenant_id=device.tenant_id,
                    subject_employee_id=employee.id,
                    device_id=device.id,
                )
                db.commit()
                raise EmployeeUnavailableError()
            self._register_failure(db, device, None, None, now, "auth.login")

        assert employee is not None and cred is not None
        if cred.pin_hash is None:
            raise PinNotSetError()

        stored = PinHash(cred.pin_hash, cred.peppered)
        ok = is_well_formed_pin(pin) and self.hasher.verify(stored, pin)
        if not ok:
            self._register_failure(db, device, employee, cred, now, "auth.login")

        self._register_success(device, cred)
        if self.hasher.needs_rehash(stored):
            new = self.hasher.hash(pin)
            cred.pin_hash, cred.peppered = new.encoded, new.peppered
        audit.record(
            db,
            "auth.login",
            "ok",
            tenant_id=device.tenant_id,
            actor_employee_id=employee.id,
            device_id=device.id,
        )
        issued = create_session(db, self.settings, employee, device)
        db.commit()
        return issued

    # --- PIN creation -------------------------------------------------------------------

    def setup_pin(
        self,
        db: Session,
        device: Device,
        employee_id: uuid.UUID,
        setup_code: str,
        new_pin: str,
    ) -> IssuedSession:
        """Redeem a one-time setup code, set the PIN and sign in."""
        now = utcnow()
        device, employee, cred = self._lock_rows(db, device, employee_id)
        self._check_locks(db, device, cred, now)
        if employee is None or not employee.is_active or cred is None:
            self._register_failure(db, device, None, None, now, "pin.setup")
        assert employee is not None and cred is not None

        code_row = db.execute(
            select(PinSetupCode)
            .where(
                PinSetupCode.code_digest == code_digest(setup_code),
                PinSetupCode.employee_id == employee.id,
                PinSetupCode.tenant_id == employee.tenant_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if code_row is None or code_row.used_at is not None or code_row.expires_at <= now:
            self._register_failure(db, device, employee, cred, now, "pin.setup")
        assert code_row is not None

        try:
            new = self.hasher.hash(new_pin)  # enforces the PIN policy
        except WeakPinError as e:
            raise WeakPinRejectedError(str(e)) from None  # code stays valid for a retry

        cred.pin_hash, cred.peppered, cred.pin_set_at = new.encoded, new.peppered, now
        self._register_success(device, cred)
        code_row.used_at = now
        self._invalidate_codes(db, employee.id, now)
        audit.record(
            db,
            "pin.setup",
            "ok",
            tenant_id=employee.tenant_id,
            actor_employee_id=employee.id,
            device_id=device.id,
        )
        issued = create_session(db, self.settings, employee, device)
        db.commit()
        return issued

    def _invalidate_codes(self, db: Session, employee_id: uuid.UUID, now: datetime) -> None:
        db.execute(
            update(PinSetupCode)
            .where(PinSetupCode.employee_id == employee_id, PinSetupCode.used_at.is_(None))
            .values(used_at=now)
        )

    def issue_setup_code(
        self, db: Session, employee: Employee, issued_by: uuid.UUID | None
    ) -> PinSetupGrant:
        now = utcnow()
        self._invalidate_codes(db, employee.id, now)
        code = new_one_time_code()
        expires = now + timedelta(seconds=self.settings.talkims_pin_setup_code_ttl_seconds)
        db.add(
            PinSetupCode(
                tenant_id=employee.tenant_id,
                employee_id=employee.id,
                code_digest=code_digest(code),
                issued_by_employee_id=issued_by,
                expires_at=expires,
            )
        )
        return PinSetupGrant(code, expires)

    # --- administrator reset ------------------------------------------------------------

    def reset_pin(self, db: Session, employee: Employee, admin_id: uuid.UUID) -> PinSetupGrant:
        """Clear the PIN and lockout, sign the employee out everywhere, issue a setup code.

        The caller must already have enforced `identity.pin.reset` on this employee.
        """
        cred = db.execute(
            select(PinCredential).where(PinCredential.employee_id == employee.id).with_for_update()
        ).scalar_one_or_none()
        if cred is None:
            cred = PinCredential(employee_id=employee.id, tenant_id=employee.tenant_id)
            db.add(cred)
        cred.pin_hash = None
        cred.peppered = False
        cred.pin_set_at = None
        cred.failed_attempts = 0
        cred.lockout_count = 0
        cred.locked_until = None
        revoked = revoke_employee_sessions(
            db, employee.tenant_id, employee.id, SessionEndReason.PIN_RESET
        )
        grant = self.issue_setup_code(db, employee, admin_id)
        audit.record(
            db,
            "pin.reset",
            "ok",
            tenant_id=employee.tenant_id,
            actor_employee_id=admin_id,
            subject_employee_id=employee.id,
            sessions_revoked=revoked,
        )
        db.commit()
        return grant
