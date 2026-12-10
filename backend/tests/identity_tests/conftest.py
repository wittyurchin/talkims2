"""Fixtures for identity tests.

Integration tests run against a real PostgreSQL server. Each test run creates a
throwaway database (talkims_test_<random>), migrates it with Alembic, and drops it at the
end. Point TALKIMS_TEST_DATABASE_URL at any database on a server where the user may
CREATE DATABASE; the default suits a local Homebrew/Postgres.app install:

    TALKIMS_TEST_DATABASE_URL=postgresql+psycopg://talkims:talkims@localhost:5432/postgres

If the server is unreachable, the DB-backed tests are skipped (unit tests still run).
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from identity_tests.support import (
    IDENTITY_TEST_ENV,
    TABLES,
    Browser,
    create_scratch_database,
    drop_database,
    make_client,
    migrate,
)


def _isolate_settings(monkeypatch) -> None:
    from talkims.identity import api as identity_api
    from talkims.identity import settings as identity_settings
    from talkims.platform import database

    for cls in (identity_settings.IdentitySettings, database.DatabaseSettings):
        monkeypatch.setitem(cls.model_config, "env_file", None)
    for k, v in IDENTITY_TEST_ENV.items():
        monkeypatch.setenv(k, v)
    identity_settings.get_identity_settings.cache_clear()
    identity_api.get_pin_service.cache_clear()
    database.reset_database_state()
    monkeypatch.setattr(identity_api, "_register_limiter", identity_api._Limiter(10, 60))


@pytest.fixture(autouse=True)
def _identity_settings(monkeypatch):
    _isolate_settings(monkeypatch)
    yield
    from talkims.identity import api as identity_api
    from talkims.identity import settings as identity_settings
    from talkims.platform import database

    identity_settings.get_identity_settings.cache_clear()
    identity_api.get_pin_service.cache_clear()
    database.reset_database_state()


@pytest.fixture(scope="session")
def database_url() -> Iterator[URL]:
    try:
        url = create_scratch_database()
    except Exception as e:  # noqa: BLE001
        pytest.skip(
            f"PostgreSQL not reachable at TALKIMS_TEST_DATABASE_URL ({e.__class__.__name__})"
        )
    try:
        migrate(url)
        yield url
    finally:
        drop_database(url)


@pytest.fixture
def db_env(database_url, monkeypatch) -> Iterator[URL]:
    """Point the app at the test database; empty every table afterwards."""
    from talkims.platform import database

    monkeypatch.setenv("TALKIMS_DATABASE_URL", database_url.render_as_string(hide_password=False))
    database.reset_database_state()
    yield database_url
    database.reset_database_state()
    engine = create_engine(database_url)
    with engine.begin() as c:
        c.execute(text(f"TRUNCATE {TABLES} CASCADE"))
    engine.dispose()


@pytest.fixture
def db(db_env):
    from talkims.platform.database import get_sessionmaker

    with get_sessionmaker()() as session:
        yield session


@pytest.fixture
def seeded(db_env):
    from talkims.identity.credentials import PinHasher
    from talkims.identity.pins import PinService
    from talkims.identity.seed import seed_demo
    from talkims.identity.settings import get_identity_settings
    from talkims.platform.database import get_sessionmaker

    settings = get_identity_settings()
    with get_sessionmaker()() as session:
        return seed_demo(session, settings, PinService(settings, PinHasher(settings)))


# --- HTTP fixtures ----------------------------------------------------------------------


@pytest.fixture
def client(db_env):
    with make_client() as c:
        yield c


@pytest.fixture
def browser(client, seeded) -> Browser:
    b = Browser(client, seeded)
    b.register()
    return b
