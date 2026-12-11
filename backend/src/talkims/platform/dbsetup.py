"""Create this checkout's database if it does not exist, then migrate it to head.

    uv run python -m talkims.platform.dbsetup

Uses TALKIMS_DATABASE_NAME, by default a name derived from this checkout (see
`checkout_database_name`), so every git worktree gets its own database. The server comes
from PGHOST/PGPORT/PGUSER/PGPASSWORD or libpq defaults.
"""

from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from talkims.platform.database import get_database_settings


def ensure_database(url: URL) -> bool:
    """Create the database named in `url` on its server. Returns True if it was created."""
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as c:
            exists = c.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": url.database}
            )
            if exists:
                return False
            c.execute(text(f'CREATE DATABASE "{url.database}"'))
            return True
    finally:
        admin.dispose()


def migrate(url: URL) -> None:
    from alembic import command
    from alembic.config import Config

    ini = Path(__file__).resolve().parents[3] / "alembic.ini"  # backend/alembic.ini
    cfg = Config(str(ini if ini.exists() else Path("alembic.ini")))
    cfg.attributes["url"] = url.render_as_string(hide_password=False)
    command.upgrade(cfg, "head")


def main() -> int:
    url = get_database_settings().url()
    created = ensure_database(url)
    migrate(url)
    where = url.render_as_string(hide_password=True)
    sys.stdout.write(f"{'Created' if created else 'Using'} database {where}; migrated to head.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
