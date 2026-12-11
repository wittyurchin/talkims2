"""Database tables, one module per feature. Importing this registers them all on
Base.metadata (Alembic and SQLAlchemy relationships need the full set)."""

from talkims.models import conversations, hr, identity, inventory, voices  # noqa: F401
