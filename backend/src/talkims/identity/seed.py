"""Create, migrate and seed this checkout's database with a fictional organisation.

    uv run python -m talkims.identity.seed

Safe to re-run: it seeds only an empty database. Inventory lives in InvenTree, seeded
once here if it is running (talkims.inventree). HR leave data
goes to every active employee who has none yet, including people added in the Voices tab.
Demo PINs are test values for fictional employees; they are stored only as Argon2id hashes.
"""

import asyncio

import aiohttp
from sqlalchemy import select
from sqlalchemy.orm import Session

from talkims.hr import seed_hr
from talkims.identity.service import hash_pin
from talkims.inventree import seed as seed_inventree
from talkims.models.identity import Employee, Organisation, Role, Site
from talkims.platform.database import _sessionmaker, create_and_migrate, database_name

ROLES = {
    "admin": "Administrator",
    "site_supervisor": "Site supervisor",
    "site_engineer": "Site engineer",
    "accounts_executive": "Accounts executive",
}
SITES = ["Pune Site", "Chakan Warehouse", "Mumbai Head Office"]
# code, name, site, role, demo PIN, active
EMPLOYEES = [
    ("ACM-001", "Priya Nair", "Mumbai Head Office", "admin", "481537", True),
    ("ACM-002", "Ravi Kumar", "Pune Site", "site_supervisor", "602948", True),
    ("ACM-003", "Meera Iyer", "Pune Site", "site_engineer", "735160", True),
    ("ACM-004", "Sanjay Patel", "Mumbai Head Office", "accounts_executive", "518273", True),
    ("ACM-005", "Kavita Rao", "Chakan Warehouse", "site_engineer", "264019", False),
]


def seed(db: Session) -> bool:
    if db.scalar(select(Organisation.id)):
        return False
    org = Organisation(name="Acme Infra Pvt Ltd")
    db.add(org)
    db.flush()
    roles = {k: Role(tenant_id=org.id, key=k, name=n) for k, n in ROLES.items()}
    sites = {n: Site(tenant_id=org.id, name=n) for n in SITES}
    db.add_all([*roles.values(), *sites.values()])
    db.flush()
    for code, name, site, role, pin, active in EMPLOYEES:
        db.add(
            Employee(
                tenant_id=org.id,
                code=code,
                name=name,
                site_id=sites[site].id,
                active=active,
                pin_hash=hash_pin(pin),
                roles=[roles[role]],
            )
        )
    db.commit()
    seed_hr(db)
    return True


if __name__ == "__main__":
    create_and_migrate()
    with _sessionmaker()() as db:
        created = seed(db)
        leave = seed_hr(db)  # employees without leave data yet
    print(f"Database {database_name()}: {'seeded' if created else 'already seeded'}.")
    try:
        print("InvenTree seeded." if asyncio.run(seed_inventree()) else "InvenTree already seeded.")
    except (aiohttp.ClientError, OSError) as e:
        print(f"InvenTree not reachable ({e}); start deploy/inventree and re-run.")
    if leave:
        print("HR leave data seeded.")
