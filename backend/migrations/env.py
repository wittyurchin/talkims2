"""Alembic environment. Uses the application's metadata and database settings."""

from alembic import context
from sqlalchemy import engine_from_config, pool

import talkims.audit.models  # noqa: F401  (register tables on Base.metadata)
import talkims.identity.models  # noqa: F401
import talkims.policy.models  # noqa: F401
from talkims.platform.database import Base, get_database_settings

config = context.config
target_metadata = Base.metadata


def _url() -> str:
    # An explicit URL (tests, `alembic -x url=...`) wins over the environment.
    return (
        context.get_x_argument(as_dictionary=True).get("url")
        or config.attributes.get("url")
        or get_database_settings().talkims_database_url.get_secret_value()
    )


def run_migrations_offline() -> None:
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        {"sqlalchemy.url": _url()}, prefix="sqlalchemy.", poolclass=pool.NullPool
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
