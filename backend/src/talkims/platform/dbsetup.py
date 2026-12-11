"""Create this checkout's database if it does not exist, then migrate it to head.

    uv run python -m talkims.platform.dbsetup

Uses TALKIMS_DATABASE_URL, or by default a database named after this checkout (see
`checkout_database_name`), so every git worktree gets its own database.
"""

from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy import create_engine, make_url, text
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
    url = make_url(get_database_settings().talkims_database_url.get_secret_value())
    created = ensure_database(url)
    migrate(url)
    where = url.render_as_string(hide_password=True)
    sys.stdout.write(f"{'Created' if created else 'Using'} database {where}; migrated to head.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
