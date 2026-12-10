"""PostgreSQL access for the api process (SQLAlchemy 2, psycopg 3).

Only the api process uses this module. The agent worker never receives database
credentials (blueprint section 6.1), which is why the URL is not part of the shared
LiveKit settings and is passed to the api container alone.

The engine is created lazily on first use, so importing the app (or running the P1 tests)
does not require a reachable database.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import DateTime, Engine, MetaData, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.types import TypeDecorator

from talkims.platform import config

# Deterministic constraint names, so Alembic migrations are stable and reviewable.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class UTCDateTime(TypeDecorator[datetime]):
    """timestamptz that always returns aware UTC datetimes and rejects naive ones."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("naive datetime passed to a UTC column")
        return value

    def process_result_value(self, value: datetime | None, dialect) -> datetime | None:
        return value.astimezone(UTC) if value is not None else None


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {datetime: UTCDateTime()}


class UUIDPrimaryKey:
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=config._ENV_FILES, extra="ignore")

    talkims_database_url: SecretStr = Field(
        default=SecretStr("postgresql+psycopg://talkims:talkims@localhost:5432/talkims"),
        description="SQLAlchemy URL. Use the postgresql+psycopg:// driver.",
    )
    talkims_database_echo: bool = False


@lru_cache
def get_database_settings() -> DatabaseSettings:
    return DatabaseSettings()


@lru_cache
def get_engine() -> Engine:
    s = get_database_settings()
    return create_engine(
        s.talkims_database_url.get_secret_value(),
        echo=s.talkims_database_echo,
        pool_pre_ping=True,
    )


@lru_cache
def get_sessionmaker() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def reset_database_state() -> None:
    """Dispose the pool and forget cached settings (tests, and simulated restarts)."""
    if get_engine.cache_info().currsize:
        get_engine().dispose()
    get_sessionmaker.cache_clear()
    get_engine.cache_clear()
    get_database_settings.cache_clear()


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one transaction-scoped session per request.

    Services call `commit()` themselves where an outcome must persist even if the
    request then fails (for example a failed-PIN counter before returning 401).
    """
    session = get_sessionmaker()()
    try:
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()
