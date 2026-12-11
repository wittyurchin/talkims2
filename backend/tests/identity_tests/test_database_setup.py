"""Per-checkout database naming and the create-and-migrate setup command."""

import re
import secrets
from pathlib import Path

from sqlalchemy import create_engine, inspect, make_url

from identity_tests.support import ADMIN_URL, drop_database
from talkims.platform.database import DatabaseSettings, checkout_database_name, checkout_root
from talkims.platform.dbsetup import ensure_database, migrate


def test_each_worktree_gets_its_own_database_name():
    main = checkout_database_name(Path("/repos/talkims"))
    wt_a = checkout_database_name(Path("/repos/talkims/.claude/worktrees/feature-a"))
    wt_b = checkout_database_name(Path("/repos/talkims/.claude/worktrees/feature-b"))
    other_clone = checkout_database_name(Path("/elsewhere/.claude/worktrees/feature-a"))
    assert len({main, wt_a, wt_b, other_clone}) == 4
    assert wt_a.startswith("talkims_feature_a_")
    for name in (main, wt_a, wt_b, other_clone):
        assert re.fullmatch(r"[a-z0-9_]{1,63}", name)


def test_long_directory_names_stay_valid_identifiers():
    name = checkout_database_name(Path("/r/" + "Very-Long Worktree Name!" * 10))
    assert len(name) <= 63 and re.fullmatch(r"[a-z0-9_]+", name)


def test_default_url_points_at_this_checkouts_database(monkeypatch):
    monkeypatch.delenv("TALKIMS_DATABASE_URL", raising=False)
    url = make_url(DatabaseSettings().talkims_database_url.get_secret_value())
    assert url.database == checkout_database_name(checkout_root())
    assert url.drivername == "postgresql+psycopg"


def test_setup_creates_missing_database_once_and_migrates(database_url):
    url = make_url(ADMIN_URL).set(database=f"talkims_setup_{secrets.token_hex(4)}")
    try:
        assert ensure_database(url) is True
        assert ensure_database(url) is False  # idempotent
        migrate(url)
        engine = create_engine(url)
        assert "employees" in inspect(engine).get_table_names()
        engine.dispose()
    finally:
        drop_database(url)
