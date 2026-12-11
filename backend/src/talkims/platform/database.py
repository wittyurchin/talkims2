"""PostgreSQL for the api process. The agent worker never connects to the database.

The database name comes from TALKIMS_DATABASE_NAME, by default derived from this
checkout so every git worktree has its own. Server and login come from libpq's
PGHOST/PGPORT/PGUSER/PGPASSWORD (default: local server as the current OS user).
"""

import hashlib
import os
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

from sqlalchemy import URL, DateTime, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True)}


def utcnow() -> datetime:
    return datetime.now(UTC)


def database_name() -> str:
    if name := os.environ.get("TALKIMS_DATABASE_NAME"):
        return name
    root = Path(__file__).resolve().parents[4]  # the checkout: main repo or a worktree
    slug = re.sub(r"[^a-z0-9]+", "_", root.name.lower()).strip("_")[:40]
    return f"talkims_{slug}_{hashlib.sha1(str(root).encode()).hexdigest()[:6]}"


def database_url(name: str | None = None) -> URL:
    return URL.create("postgresql+psycopg", database=name or database_name())


@lru_cache
def _sessionmaker() -> sessionmaker[Session]:
    return sessionmaker(create_engine(database_url(), pool_pre_ping=True), expire_on_commit=False)


def reset() -> None:
    """Forget the engine (tests, and when TALKIMS_DATABASE_NAME changes)."""
    _sessionmaker.cache_clear()


def get_db() -> Iterator[Session]:
    with _sessionmaker()() as db:
        yield db


def create_and_migrate(name: str | None = None) -> None:
    """Create the database if missing, then run Alembic migrations to head."""
    from alembic import command
    from alembic.config import Config

    url = database_url(name)
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        if not c.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": url.database}):
            c.execute(text(f'CREATE DATABASE "{url.database}"'))
    admin.dispose()
    cfg = Config(str(Path(__file__).resolve().parents[3] / "alembic.ini"))
    cfg.attributes["url"] = url.render_as_string(hide_password=False)
    command.upgrade(cfg, "head")
