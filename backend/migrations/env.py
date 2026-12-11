"""Alembic environment. Uses the application's metadata and database settings."""

from alembic import context
from sqlalchemy import engine_from_config, pool

import talkims.conversations  # noqa: F401
import talkims.identity.models  # noqa: F401  (registers tables on Base.metadata)
import talkims.models.inventory  # noqa: F401
import talkims.voiceid  # noqa: F401
from talkims.platform.database import Base, database_url

config = context.config
target_metadata = Base.metadata


def _url() -> str:
    # An explicit URL (create_and_migrate) wins; otherwise TALKIMS_DATABASE_NAME.
    return config.attributes.get("url") or database_url().render_as_string(hide_password=False)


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
