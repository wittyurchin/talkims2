"""Helpers shared by identity tests (importable; fixtures live in conftest.py)."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

# Maintenance database on the test server. The server comes from PGHOST/PGPORT/PGUSER/
# PGPASSWORD or libpq defaults, exactly as for the app.
ADMIN_URL = URL.create("postgresql+psycopg", database="postgres")
WORKER_TOKEN = "worker-service-token-for-tests-0123456789abcdef"

# Fast Argon2 parameters for tests (production defaults are much heavier).
IDENTITY_TEST_ENV = {
    "TALKIMS_PIN_ARGON2_TIME_COST": "1",
    "TALKIMS_PIN_ARGON2_MEMORY_KIB": "8192",
    "TALKIMS_PIN_ARGON2_PARALLELISM": "1",
    "TALKIMS_PIN_PEPPER": "test-pepper-not-a-real-secret",
    "TALKIMS_WORKER_SERVICE_TOKEN": WORKER_TOKEN,
}


def create_scratch_database(prefix: str = "talkims_test") -> URL:
    admin = ADMIN_URL
    name = f"{prefix}_{secrets.token_hex(4)}"
    engine = create_engine(admin, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as c:
            c.execute(text(f'CREATE DATABASE "{name}"'))
    finally:
        engine.dispose()
    return admin.set(database=name)


def drop_database(url: URL) -> None:
    engine = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{url.database}" WITH (FORCE)'))
    finally:
        engine.dispose()


def migrate(url: URL, revision: str = "head", *, down: bool = False) -> None:
    from alembic import command
    from alembic.config import Config

    here = os.path.dirname(__file__)
    cfg = Config(os.path.join(here, "..", "..", "alembic.ini"))
    cfg.attributes["url"] = url.render_as_string(hide_password=False)
    (command.downgrade if down else command.upgrade)(cfg, revision)


TABLES = (
    "worker_session_grants, auth_sessions, pin_setup_codes, pin_credentials, "
    "device_registration_codes, devices, role_assignments, role_permissions, roles, "
    "employees, sites, organisations, audit_events"
)


PINS = {
    "ACM-001": "481537",  # Priya, admin
    "ACM-002": "602948",  # Ravi, site supervisor (Pune)
    "ACM-003": "735160",  # Meera, site engineer (Pune)
    "ACM-004": "290418",  # Arjun, site supervisor (Chakan)
    "ACM-005": "518273",  # Sanjay, accounts
}


def make_client():
    from fastapi.testclient import TestClient

    from talkims import main

    return TestClient(
        main.create_app(), base_url="https://testserver", headers={"X-TalkIMS-Client": "web"}
    )


@dataclass
class Browser:
    """A registered device (its own cookie jar) and helpers for the identity API."""

    client: object
    seed: object

    def register(self, code: str | None = None) -> dict:
        r = self.client.post(
            "/api/identity/devices/register", json={"code": code or self.seed.device_code}
        )
        assert r.status_code == 200, r.text
        return r.json()

    def setup_pin(self, emp_code: str, pin: str | None = None):
        return self.client.post(
            "/api/identity/pin/setup",
            json={
                "employee_id": str(self.seed.employee_ids[emp_code]),
                "setup_code": self.seed.setup_codes[emp_code],
                "new_pin": pin or PINS[emp_code],
            },
        )

    def login(self, emp_code: str, pin: str | None = None):
        return self.client.post(
            "/api/identity/login",
            json={
                "employee_id": str(self.seed.employee_ids[emp_code]),
                "pin": pin or PINS[emp_code],
            },
        )

    def sign_in(self, emp_code: str) -> str:
        """Set the PIN (first time) or log in; return the access token."""
        r = self.setup_pin(emp_code) if emp_code in self.seed.setup_codes else self.login(emp_code)
        assert r.status_code == 200, r.text
        self.seed.setup_codes.pop(emp_code, None)
        return r.json()["access_token"]


def new_device_code(seed, *, kind: str = "shared", site: str | None = "PUN") -> str:
    from talkims.identity import devices
    from talkims.identity.models import DeviceKind
    from talkims.identity.settings import get_identity_settings
    from talkims.platform.database import get_sessionmaker

    with get_sessionmaker()() as s:
        code, _ = devices.issue_registration_code(
            s,
            get_identity_settings(),
            tenant_id=seed.tenant_id,
            kind=DeviceKind(kind),
            label="test device",
            site_id=seed.site_ids[site] if site else None,
            issued_by=None,
        )
        s.commit()
    return code


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}
