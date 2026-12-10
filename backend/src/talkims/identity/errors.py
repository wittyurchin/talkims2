"""Identity failures, with a stable machine code the client can branch on."""

from __future__ import annotations

from datetime import datetime
from typing import Any


class IdentityError(Exception):
    status_code = 400
    code = "identity_error"
    message = "Request could not be completed."

    def __init__(self, message: str | None = None, **extra: Any) -> None:
        super().__init__(message or self.message)
        self.message = message or self.message
        self.extra = extra

    def body(self) -> dict[str, Any]:
        out: dict[str, Any] = {"code": self.code, "message": self.message}
        for k, v in self.extra.items():
            out[k] = v.isoformat() if isinstance(v, datetime) else v
        return out


class DeviceNotRegisteredError(IdentityError):
    status_code = 401
    code = "device_not_registered"
    message = "This device is not registered with TalkIMS."


class InvalidCodeError(IdentityError):
    status_code = 400
    code = "invalid_code"
    message = "That code is not valid or has expired."


class InvalidPinError(IdentityError):
    status_code = 401
    code = "invalid_pin"
    message = "Incorrect PIN."


class EmployeeLockedError(IdentityError):
    status_code = 423
    code = "employee_locked"
    message = "Too many incorrect attempts. Sign-in is locked for now."


class DeviceLockedError(IdentityError):
    status_code = 423
    code = "device_locked"
    message = "Too many incorrect attempts on this device. Try again later."


class PinNotSetError(IdentityError):
    status_code = 409
    code = "pin_setup_required"
    message = "This employee has no PIN yet. Enter the setup code from your administrator."


class WeakPinRejectedError(IdentityError):
    status_code = 422
    code = "weak_pin"


class EmployeeUnavailableError(IdentityError):
    status_code = 403
    code = "employee_unavailable"
    message = "This employee cannot sign in."


class NotFoundError(IdentityError):
    status_code = 404
    code = "not_found"
    message = "Not found."


class SessionInvalidError(IdentityError):
    """Missing, expired or revoked session. `reason` says which (safe to show)."""

    status_code = 401
    code = "session_invalid"
    message = "You are signed out."

    def __init__(self, reason: str, message: str | None = None) -> None:
        super().__init__(message, reason=reason)
        self.reason = reason


class ForbiddenError(IdentityError):
    status_code = 403
    code = "forbidden"
    message = "Not allowed."


class RateLimitedError(IdentityError):
    status_code = 429
    code = "rate_limited"
    message = "Too many attempts. Wait a minute."


class NotConfiguredError(IdentityError):
    status_code = 503
    code = "not_configured"
    message = "This integration is not configured."
