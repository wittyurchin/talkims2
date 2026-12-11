"""Identity HTTP API: employee picker, PIN login, refresh, logout, admin PIN reset."""

import uuid

from fastapi import APIRouter, Depends, FastAPI, Header, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from talkims.identity import service
from talkims.identity.models import AuthSession, Employee
from talkims.identity.service import AuthError, Identity, Tokens
from talkims.platform.database import get_db

router = APIRouter(prefix="/api/identity", tags=["identity"])


class LoginIn(BaseModel):
    employee_id: uuid.UUID
    pin: str = Field(max_length=16, repr=False)
    device_id: str = Field(min_length=8, max_length=64)


class RefreshIn(BaseModel):
    refresh_token: str = Field(repr=False)


class PinIn(BaseModel):
    pin: str = Field(max_length=16, repr=False)


def current_session(
    authorization: str = Header(default=""), db: Session = Depends(get_db)
) -> AuthSession:
    return service.authenticate(db, authorization.removeprefix("Bearer ").strip())


@router.get("/employees")
def employees(db: Session = Depends(get_db)) -> list[dict]:
    rows = db.scalars(select(Employee).where(Employee.active).order_by(Employee.name))
    return [
        {"id": e.id, "name": e.name, "code": e.code, "site": e.site.name if e.site else None}
        for e in rows
    ]


@router.post("/login")
def login(body: LoginIn, db: Session = Depends(get_db)) -> Tokens:
    return service.login(db, body.employee_id, body.pin, body.device_id)


@router.post("/refresh")
def refresh(body: RefreshIn, db: Session = Depends(get_db)) -> Tokens:
    return service.refresh(db, body.refresh_token)


@router.get("/me")
def me(s: AuthSession = Depends(current_session)) -> Identity:
    return service.identity_of(s)


@router.post("/logout", status_code=204)
def logout(s: AuthSession = Depends(current_session), db: Session = Depends(get_db)) -> Response:
    service.logout(db, s)
    return Response(status_code=204)


@router.post("/employees/{employee_id}/pin", status_code=204)
def reset_pin(
    employee_id: uuid.UUID,
    body: PinIn,
    s: AuthSession = Depends(current_session),
    db: Session = Depends(get_db),
) -> Response:
    service.reset_pin(db, service.identity_of(s), employee_id, body.pin)
    return Response(status_code=204)


def install(app: FastAPI) -> None:
    app.include_router(router)

    @app.exception_handler(AuthError)
    def _auth_error(_: Request, e: AuthError) -> JSONResponse:
        return JSONResponse({"detail": e.detail}, status_code=e.status)
