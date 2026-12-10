"""Device registration: a browser becomes a tenant device by redeeming an admin code.

The device credential is the tenant anchor for everything before sign-in: listing
employees for the picker (so the directory is never public) and counting failed PIN
attempts per device.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from talkims.audit import service as audit
from talkims.identity.credentials import code_digest, new_one_time_code, new_token, token_digest
from talkims.identity.errors import DeviceNotRegisteredError, InvalidCodeError, NotFoundError
from talkims.identity.models import (
    Device,
    DeviceKind,
    DeviceRegistrationCode,
    Organisation,
    Site,
)
from talkims.identity.settings import IdentitySettings
from talkims.platform.database import utcnow

_LAST_SEEN_RESOLUTION = timedelta(minutes=5)


def issue_registration_code(
    db: Session,
    settings: IdentitySettings,
    *,
    tenant_id: uuid.UUID,
    kind: DeviceKind,
    label: str,
    site_id: uuid.UUID | None,
    issued_by: uuid.UUID | None,
) -> tuple[str, DeviceRegistrationCode]:
    """Create a one-time registration code. The plaintext is returned once, never stored."""
    if site_id is not None:
        site = db.get(Site, site_id)
        if site is None or site.tenant_id != tenant_id:
            raise NotFoundError("Unknown site.")
    code = new_one_time_code()
    row = DeviceRegistrationCode(
        tenant_id=tenant_id,
        code_digest=code_digest(code),
        kind=kind,
        site_id=site_id,
        label=label,
        issued_by_employee_id=issued_by,
        expires_at=utcnow() + timedelta(seconds=settings.talkims_device_code_ttl_seconds),
    )
    db.add(row)
    audit.record(
        db,
        "device.code_issued",
        "ok",
        tenant_id=tenant_id,
        actor_employee_id=issued_by,
        kind=str(kind),
        site_id=site_id,
    )
    db.flush()
    return code, row


def register_device(db: Session, code: str, label: str | None) -> tuple[Device, str]:
    """Redeem a registration code. Returns the device and its secret (shown once)."""
    now = utcnow()
    row = db.execute(
        select(DeviceRegistrationCode)
        .where(DeviceRegistrationCode.code_digest == code_digest(code))
        .with_for_update()
    ).scalar_one_or_none()
    if row is None or row.used_at is not None or row.expires_at <= now:
        audit.record(
            db,
            "device.register",
            "invalid_code",
            tenant_id=row.tenant_id if row else None,
            reason="unknown" if row is None else ("used" if row.used_at else "expired"),
        )
        db.commit()
        raise InvalidCodeError()
    org = db.get(Organisation, row.tenant_id)
    if org is None or not org.is_active:
        raise InvalidCodeError()

    secret = new_token("device")
    device = Device(
        tenant_id=row.tenant_id,
        label=(label or row.label).strip()[:120] or row.label,
        kind=row.kind,
        site_id=row.site_id,
        secret_digest=token_digest(secret),
    )
    db.add(device)
    db.flush()
    row.used_at = now
    row.device_id = device.id
    audit.record(db, "device.register", "ok", tenant_id=row.tenant_id, device_id=device.id)
    db.commit()
    return device, secret


def authenticate_device(db: Session, secret: str | None, *, for_update: bool = False) -> Device:
    if not secret:
        raise DeviceNotRegisteredError()
    q = select(Device).where(Device.secret_digest == token_digest(secret))
    if for_update:
        q = q.with_for_update()
    device = db.execute(q).scalar_one_or_none()
    if device is None or device.revoked_at is not None:
        raise DeviceNotRegisteredError()
    org = db.get(Organisation, device.tenant_id)
    if org is None or not org.is_active:
        raise DeviceNotRegisteredError()
    now = utcnow()
    if now - device.last_seen_at > _LAST_SEEN_RESOLUTION:
        device.last_seen_at = now
    return device
