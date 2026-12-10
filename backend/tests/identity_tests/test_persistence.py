"""Integration: migrations, seed idempotency, and lockout counting under concurrency."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import create_engine, inspect, select

from identity_tests.support import create_scratch_database, drop_database, migrate
from talkims.identity.credentials import PinHasher
from talkims.identity.errors import EmployeeLockedError, InvalidPinError
from talkims.identity.models import Device, Employee, PinCredential
from talkims.identity.pins import PinService
from talkims.identity.seed import seed_demo
from talkims.identity.settings import get_identity_settings
from talkims.platform.database import Base, get_sessionmaker


def test_migrations_upgrade_downgrade_and_match_models(database_url):
    url = create_scratch_database("talkims_migrate")
    try:
        migrate(url)
        engine = create_engine(url)
        tables = set(inspect(engine).get_table_names())
        assert set(Base.metadata.tables) <= tables

        from alembic.autogenerate import compare_metadata
        from alembic.migration import MigrationContext

        with engine.connect() as c:
            diff = compare_metadata(MigrationContext.configure(c), Base.metadata)
        assert diff == [], diff

        migrate(url, "base", down=True)
        assert set(inspect(engine).get_table_names()) == {"alembic_version"}
        migrate(url)
        engine.dispose()
    finally:
        drop_database(url)


def test_seed_is_idempotent(db_env):
    settings = get_identity_settings()
    pins = PinService(settings, PinHasher(settings))
    with get_sessionmaker()() as db:
        first = seed_demo(db, settings, pins)
        second = seed_demo(db, settings, pins)
        assert first.employee_ids == second.employee_ids
        assert db.scalar(select(Employee).where(Employee.employee_code == "ACM-002")) is not None
        assert len(db.scalars(select(Employee)).all()) == 7
        # New setup codes replace the old ones.
        assert first.setup_codes["ACM-002"] != second.setup_codes["ACM-002"]


def test_concurrent_wrong_pins_are_counted_exactly(browser):
    """Parallel guesses cannot exceed the attempt limit (row locks serialise them)."""
    browser.sign_in("ACM-003")
    settings = get_identity_settings()
    pins = PinService(settings, PinHasher(settings))
    emp_id = browser.seed.employee_ids["ACM-003"]
    with get_sessionmaker()() as db:
        device_id = db.scalars(select(Device.id)).one()

    def attempt(_):
        with get_sessionmaker()() as db:
            device = db.get(Device, device_id)
            try:
                pins.login(db, device, emp_id, "999111")
            except InvalidPinError:
                return "invalid"
            except EmployeeLockedError:
                return "locked"
        return "ok"

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(attempt, range(12)))

    assert outcomes.count("invalid") == 4
    assert outcomes.count("locked") == 8
    with get_sessionmaker()() as db:
        cred = db.get(PinCredential, emp_id)
        assert cred.lockout_count == 1 and cred.locked_until is not None


@pytest.mark.parametrize("pepper", [None, "another-pepper-value"])
def test_pepper_misconfiguration_fails_closed(browser, monkeypatch, pepper):
    """A removed or changed pepper never lets a PIN through (rotation needs PIN resets)."""
    from talkims.identity import api as identity_api

    browser.sign_in("ACM-003")
    if pepper is None:
        monkeypatch.delenv("TALKIMS_PIN_PEPPER")
        get_identity_settings.cache_clear()
        identity_api.get_pin_service.cache_clear()
        # Peppered hashes can't be verified without the pepper: sign-in fails closed.
        with pytest.raises(RuntimeError):
            browser.login("ACM-003")
        return
    # Rotation without a reset is not supported: the old pepper is needed to verify.
    monkeypatch.setenv("TALKIMS_PIN_PEPPER", pepper)
    get_identity_settings.cache_clear()
    identity_api.get_pin_service.cache_clear()
    assert browser.login("ACM-003").status_code == 401
