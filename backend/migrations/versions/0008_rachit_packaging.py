"""the demo organisation becomes Rachit Packaging: rename it, its sites and roles in place

Databases seeded as Acme Infra (construction) keep their employees and voice samples.

Revision ID: 0008
Revises: 0007
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PLANT = "Govindpura Plant"


def upgrade() -> None:
    op.execute(
        "UPDATE organisations SET name = 'Rachit Packaging' WHERE name = 'Acme Infra Pvt Ltd'"
    )
    op.execute(f"UPDATE sites SET name = '{PLANT}' WHERE name = 'Pune Site'")
    op.execute("UPDATE sites SET name = 'Bhopal Office' WHERE name = 'Mumbai Head Office'")
    # The other construction sites merge into the plant.
    op.execute(f"""
        UPDATE employees e SET site_id = plant.id
        FROM sites old, sites plant
        WHERE e.site_id = old.id AND old.name IN ('Chakan Warehouse', 'Nashik Site')
          AND plant.tenant_id = old.tenant_id AND plant.name = '{PLANT}'
    """)
    op.execute("""
        DELETE FROM sites WHERE name IN ('Chakan Warehouse', 'Nashik Site')
          AND id NOT IN (SELECT site_id FROM employees WHERE site_id IS NOT NULL)
    """)
    op.execute("UPDATE roles SET name = 'Production supervisor' WHERE key = 'site_supervisor'")
    op.execute("UPDATE roles SET name = 'Store incharge' WHERE key = 'site_engineer'")


def downgrade() -> None:
    raise NotImplementedError("a rename of demo data; re-seed for the old organisation")
