"""Identity HTTP API.

Browser endpoints (/api/identity):
  Device credential and refresh token are HttpOnly, SameSite=Strict cookies the page
  script cannot read. The access token is returned in the body, kept in memory by the
  client, and sent as `Authorization: Bearer`. Every authenticated request must come
  from the device the session was created on. State-changing requests must carry
  `X-TalkIMS-Client: web` (a header a cross-site form cannot set).

Internal endpoints (/internal/identity) are for the LiveKit worker only and require the
worker service token. Keep them off the public network (the web proxy only forwards
/api).
"""

from __future__ import annotations

import hmac
import logging
import time
import uuid
from collections import defaultdict, deque
from functools import lru_cache

from fastapi import APIRouter, Depends, FastAPI, Header, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from talkims.identity import devices as device_svc
from talkims.identity import directory, sessions
from talkims.identity import worker_contract as contract
from talkims.identity.context import RequestContext, build_context
from talkims.identity.credentials import PinHasher
from talkims.identity.errors import (
    ForbiddenError,
    IdentityError,
    NotConfiguredError,
    RateLimitedError,
    SessionInvalidError,
)
from talkims.identity.models import (
    Device,
    DeviceKind,
    EmployeeStatus,
    Organisation,
    SessionEndReason,
    Site,
)
from talkims.identity.pins import PinService
from talkims.identity.schemas import (
    AdminEmployeeOut,
    AuthContextOut,
    DeviceCodeIn,
    DeviceCodeOut,
    DeviceOut,
    DeviceRegisterIn,
    EmployeeStatusIn,
    IntrospectIn,
    IntrospectOut,
    LoginCandidateOut,
    LoginIn,
    OrganisationOut,
    PinSetupIn,
    ReferenceExchangeIn,
    RevokedOut,
    RoleOut,
    SetupCodeOut,
    SiteOut,
    TokenOut,
    WorkerSessionOut,
)
from talkims.identity.settings import IdentitySettings, get_identity_settings
from talkims.platform.database import get_db, utcnow
from talkims.policy import PermissionDeniedError, Target, enforce

logger = logging.getLogger("talkims.identity")

DEVICE_COOKIE = "talkims_device"
REFRESH_COOKIE = "talkims_refresh"
DEVICE_COOKIE_PATH = "/api"  # the voice endpoint will need it too
REFRESH_COOKIE_PATH = "/api/identity"
CLIENT_HEADER = "X-TalkIMS-Client"
DEVICE_COOKIE_MAX_AGE = 400 * 24 * 3600  # browser maximum


@lru_cache
def get_pin_service() -> PinService:
    settings = get_identity_settings()
    return PinService(settings, PinHasher(settings))


# --- dependencies -----------------------------------------------------------------------


def require_client_header(x_talkims_client: str | None = Header(default=None)) -> None:
    if x_talkims_client != "web":
        raise ForbiddenError("Missing client header.")


def current_device(request: Request, db: Session = Depends(get_db)) -> Device:
    return device_svc.authenticate_device(db, request.cookies.get(DEVICE_COOKIE))


def _bearer(authorization: str | None) -> str | None:
    if authorization and authorization[:7].lower() == "bearer ":
        return authorization[7:].strip() or None
    return None


def _auth(touch: bool):
    def dep(
        request: Request,
        db: Session = Depends(get_db),
        device: Device = Depends(current_device),
        authorization: str | None = Header(default=None),
    ) -> RequestContext:
        _, ctx = sessions.resolve_access_token(
            db,
            _bearer(authorization),
            device=device,
            touch=touch,
            correlation_id=request.headers.get("x-request-id") or uuid.uuid4().hex,
        )
        if touch:
            db.commit()
        return ctx

    return dep


passive_auth = _auth(touch=False)  # reading state must not keep an idle session alive
active_auth = _auth(touch=True)


# --- cookies ----------------------------------------------------------------------------


def _set_cookie(
    response: Response, settings: IdentitySettings, name: str, value: str, path: str, age: int
) -> None:
    response.set_cookie(
        name,
        value,
        max_age=age,
        path=path,
        httponly=True,
        secure=settings.talkims_cookie_secure,
        samesite="strict",
    )


def _token_response(
    response: Response, settings: IdentitySettings, db: Session, issued: sessions.IssuedSession
) -> TokenOut:
    remaining = max(int((issued.session.absolute_expires_at - utcnow()).total_seconds()), 0)
    _set_cookie(
        response, settings, REFRESH_COOKIE, issued.refresh_token, REFRESH_COOKIE_PATH, remaining
    )
    ctx = build_context(db, issued.session)
    return TokenOut(
        access_token=issued.access_token,
        access_expires_at=issued.access_expires_at,
        context=AuthContextOut.of(ctx),
    )


# --- rate limiting for the unauthenticated registration endpoint -----------------------


class _Limiter:
    def __init__(self, max_requests: int, window_seconds: float) -> None:
        self.max, self.window = max_requests, window_seconds
        self.hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        q = self.hits[key]
        while q and now - q[0] > self.window:
            q.popleft()
        if len(q) >= self.max:
            return False
        q.append(now)
        return True


_register_limiter = _Limiter(10, 60)


# --- public browser API -----------------------------------------------------------------

public = APIRouter(prefix="/api/identity", tags=["identity"])


def _device_out(db: Session, device: Device) -> DeviceOut:
    org = db.get(Organisation, device.tenant_id)
    site = db.get(Site, device.site_id) if device.site_id else None
    return DeviceOut(
        id=device.id,
        label=device.label,
        kind=device.kind,
        organisation=OrganisationOut(id=org.id, name=org.name),  # type: ignore[union-attr]
        site=SiteOut(id=site.id, code=site.code, name=site.name) if site else None,
    )


@public.post(
    "/devices/register", response_model=DeviceOut, dependencies=[Depends(require_client_header)]
)
def register_device(
    body: DeviceRegisterIn,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: IdentitySettings = Depends(get_identity_settings),
) -> DeviceOut:
    client = request.client.host if request.client else "unknown"
    if not _register_limiter.allow(client):
        raise RateLimitedError()
    device, secret = device_svc.register_device(db, body.code, body.label)
    _set_cookie(
        response, settings, DEVICE_COOKIE, secret, DEVICE_COOKIE_PATH, DEVICE_COOKIE_MAX_AGE
    )
    return _device_out(db, device)


@public.get("/device", response_model=DeviceOut)
def get_device(db: Session = Depends(get_db), device: Device = Depends(current_device)):
    return _device_out(db, device)


@public.get("/employees", response_model=list[LoginCandidateOut])
def list_login_candidates(
    db: Session = Depends(get_db), device: Device = Depends(current_device)
) -> list[LoginCandidateOut]:
    return [
        LoginCandidateOut(
            id=c.employee_id,
            display_name=c.display_name,
            employee_code=c.employee_code,
            site_name=c.site_name,
            pin_set=c.pin_set,
            locked_until=c.locked_until,
        )
        for c in directory.login_candidates(db, device)
    ]


@public.post("/login", response_model=TokenOut, dependencies=[Depends(require_client_header)])
def login(
    body: LoginIn,
    response: Response,
    db: Session = Depends(get_db),
    device: Device = Depends(current_device),
    settings: IdentitySettings = Depends(get_identity_settings),
    pins: PinService = Depends(get_pin_service),
) -> TokenOut:
    issued = pins.login(db, device, body.employee_id, body.pin)
    return _token_response(response, settings, db, issued)


@public.post("/pin/setup", response_model=TokenOut, dependencies=[Depends(require_client_header)])
def setup_pin(
    body: PinSetupIn,
    response: Response,
    db: Session = Depends(get_db),
    device: Device = Depends(current_device),
    settings: IdentitySettings = Depends(get_identity_settings),
    pins: PinService = Depends(get_pin_service),
) -> TokenOut:
    issued = pins.setup_pin(db, device, body.employee_id, body.setup_code, body.new_pin)
    return _token_response(response, settings, db, issued)


@public.post(
    "/session/refresh", response_model=TokenOut, dependencies=[Depends(require_client_header)]
)
def refresh(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    device: Device = Depends(current_device),
    settings: IdentitySettings = Depends(get_identity_settings),
) -> TokenOut:
    try:
        issued = sessions.refresh_session(
            db, settings, request.cookies.get(REFRESH_COOKIE), device=device
        )
    except SessionInvalidError:
        response.delete_cookie(REFRESH_COOKIE, path=REFRESH_COOKIE_PATH)
        raise
    return _token_response(response, settings, db, issued)


@public.get("/session", response_model=AuthContextOut)
def current_session(ctx: RequestContext = Depends(passive_auth)) -> AuthContextOut:
    return AuthContextOut.of(ctx)


@public.post(
    "/session/activity",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_client_header), Depends(active_auth)],
)
def session_activity() -> None:
    """The employee interacted with the app: extend the idle timeout."""


@public.post(
    "/logout", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_client_header)]
)
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    device: Device = Depends(current_device),
    authorization: str | None = Header(default=None),
) -> None:
    session = sessions.find_session_for_logout(
        db,
        device=device,
        access_token=_bearer(authorization),
        refresh_token=request.cookies.get(REFRESH_COOKIE),
    )
    if session is not None:
        sessions.end_session(db, session, SessionEndReason.LOGOUT)
        db.commit()
    response.delete_cookie(REFRESH_COOKIE, path=REFRESH_COOKIE_PATH)


# --- administration (permission-checked) ------------------------------------------------

admin = APIRouter(prefix="/api/identity/admin", tags=["identity-admin"])


def _site_out(s: Site | None) -> SiteOut | None:
    return SiteOut(id=s.id, code=s.code, name=s.name) if s else None


@admin.get("/employees", response_model=list[AdminEmployeeOut])
def admin_list_employees(
    db: Session = Depends(get_db), ctx: RequestContext = Depends(active_auth)
) -> list[AdminEmployeeOut]:
    return [
        AdminEmployeeOut(
            id=e.id,
            employee_code=e.employee_code,
            display_name=e.display_name,
            status=e.status,
            home_site=_site_out(e.home_site),
            roles=[
                RoleOut(key=a.role.key, name=a.role.name, site=_site_out(a.site))
                for a in e.role_assignments
            ],
        )
        for e in directory.admin_directory(db, ctx)
    ]


@admin.post(
    "/employees/{employee_id}/pin-reset",
    response_model=SetupCodeOut,
    dependencies=[Depends(require_client_header)],
)
def admin_reset_pin(
    employee_id: uuid.UUID,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(active_auth),
    pins: PinService = Depends(get_pin_service),
) -> SetupCodeOut:
    emp = directory.get_employee(db, ctx.tenant_id, employee_id)
    enforce(
        db, ctx, "identity.pin.reset", directory.employee_target(emp), session_id=ctx.session_id
    )
    grant = pins.reset_pin(db, emp, ctx.employee_id)
    return SetupCodeOut(setup_code=grant.code, expires_at=grant.expires_at)


@admin.post(
    "/employees/{employee_id}/status",
    response_model=AdminEmployeeOut,
    dependencies=[Depends(require_client_header)],
)
def admin_set_status(
    employee_id: uuid.UUID,
    body: EmployeeStatusIn,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(active_auth),
) -> AdminEmployeeOut:
    if employee_id == ctx.employee_id and body.status == EmployeeStatus.INACTIVE:
        raise ForbiddenError("You cannot deactivate yourself.")
    e = directory.set_employee_status(db, ctx, employee_id, EmployeeStatus(body.status))
    return AdminEmployeeOut(
        id=e.id,
        employee_code=e.employee_code,
        display_name=e.display_name,
        status=e.status,
        home_site=_site_out(e.home_site),
        roles=[
            RoleOut(key=a.role.key, name=a.role.name, site=_site_out(a.site))
            for a in e.role_assignments
        ],
    )


@admin.post(
    "/employees/{employee_id}/sessions/revoke",
    response_model=RevokedOut,
    dependencies=[Depends(require_client_header)],
)
def admin_revoke_sessions(
    employee_id: uuid.UUID,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(active_auth),
) -> RevokedOut:
    emp = directory.get_employee(db, ctx.tenant_id, employee_id)
    enforce(
        db,
        ctx,
        "identity.session.revoke",
        directory.employee_target(emp),
        session_id=ctx.session_id,
    )
    n = sessions.revoke_employee_sessions(db, ctx.tenant_id, emp.id, SessionEndReason.ADMIN_REVOKED)
    db.commit()
    return RevokedOut(sessions_revoked=n)


@admin.post(
    "/device-codes", response_model=DeviceCodeOut, dependencies=[Depends(require_client_header)]
)
def admin_issue_device_code(
    body: DeviceCodeIn,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(active_auth),
    settings: IdentitySettings = Depends(get_identity_settings),
) -> DeviceCodeOut:
    # Organisation-wide devices (no site) need the permission at ALL scope.
    enforce(
        db,
        ctx,
        "identity.device.register",
        Target(tenant_id=ctx.tenant_id, site_id=body.site_id),
        session_id=ctx.session_id,
    )
    code, row = device_svc.issue_registration_code(
        db,
        settings,
        tenant_id=ctx.tenant_id,
        kind=DeviceKind(body.kind),
        label=body.label,
        site_id=body.site_id,
        issued_by=ctx.employee_id,
    )
    db.commit()
    return DeviceCodeOut(registration_code=code, expires_at=row.expires_at)


# --- internal: LiveKit worker contract --------------------------------------------------

internal = APIRouter(prefix="/internal/identity", tags=["identity-internal"])


def require_worker(
    authorization: str | None = Header(default=None),
    settings: IdentitySettings = Depends(get_identity_settings),
) -> None:
    expected = settings.talkims_worker_service_token
    if expected is None:
        raise NotConfiguredError("Worker integration is not configured.")
    supplied = (_bearer(authorization) or "").encode()
    if not hmac.compare_digest(supplied, expected.get_secret_value().encode()):
        raise SessionInvalidError("invalid_service_token")


@internal.post(
    "/session-references/exchange",
    response_model=WorkerSessionOut,
    dependencies=[Depends(require_worker)],
)
def exchange_reference(body: ReferenceExchangeIn, db: Session = Depends(get_db)):
    ws = contract.exchange_session_reference(db, body.session_reference, room_name=body.room_name)
    return WorkerSessionOut(
        session_credential=ws.credential, context=contract.context_snapshot(ws.context)
    )


@internal.post(
    "/session-credentials/introspect",
    response_model=IntrospectOut,
    dependencies=[Depends(require_worker)],
)
def introspect(body: IntrospectIn, db: Session = Depends(get_db)) -> IntrospectOut:
    try:
        ctx = contract.resolve_worker_credential(
            db, body.session_credential, record_activity_now=body.record_activity
        )
    except SessionInvalidError as e:
        return IntrospectOut(active=False, reason=e.reason)
    return IntrospectOut(active=True, context=contract.context_snapshot(ctx))


# --- wiring -----------------------------------------------------------------------------


def _identity_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, IdentityError)
    return JSONResponse({"detail": exc.body()}, status_code=exc.status_code)


def _permission_denied(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, PermissionDeniedError)
    return JSONResponse(
        {
            "detail": {
                "code": "permission_denied",
                "message": "You do not have permission to do that.",
                "permission": exc.decision.permission,
                "reason": exc.decision.reason,
            }
        },
        status_code=status.HTTP_403_FORBIDDEN,
    )


def install(app: FastAPI) -> None:
    """Mount the identity module on the api app."""
    app.include_router(public)
    app.include_router(admin)
    app.include_router(internal)
    app.add_exception_handler(IdentityError, _identity_error)
    app.add_exception_handler(PermissionDeniedError, _permission_denied)
