"""Setup tab: links to InvenTree and Horilla, and renaming the AI colleagues."""

import pytest
from test_identity import auth, client, db_name, login  # noqa: F401  (shared fixtures)

from talkims import colleagues


def test_links_and_names(client):  # noqa: F811
    setup = client.get("/api/setup").json()
    assert setup["links"] == {"inventree": "http://localhost:8090", "hr": "http://localhost:8092"}
    assert {c: v["name"] for c, v in setup["colleagues"].items()} == {
        "general": "Maya",
        "inventory": "Ravi",
        "hr": "Shruti",
        "maintenance": "Vikram",
    }


def test_only_an_admin_renames_and_every_call_uses_the_new_names(client):  # noqa: F811
    new = {"general": "Asha", "inventory": " Vikram ", "hr": "Neha", "maintenance": "Kabir"}
    assert client.put("/api/setup/colleagues", json=new).status_code == 401
    ravi = auth(login(client, "ACM-002").json()["access_token"])
    assert client.put("/api/setup/colleagues", json=new, headers=ravi).status_code == 403
    admin = auth(login(client, "ACM-001").json()["access_token"])
    shared = new | {"hr": "asha"}
    assert client.put("/api/setup/colleagues", json=shared, headers=admin).status_code == 422
    assert client.put("/api/setup/colleagues", json=new, headers=admin).status_code == 200

    team = client.get("/api/setup").json()["colleagues"]  # what the worker reads per call
    assert {c: v["name"] for c, v in team.items()} == new | {"inventory": "Vikram"}
    assert client.get("/api/agent-voices").json()["names"]["inventory"] == "Vikram"
    try:
        colleagues.use({c: v["name"] for c, v in team.items()})
        assert colleagues.name("hr") == "Neha" and "You are Vikram," in colleagues.introduction(
            "inventory"
        )
        with pytest.raises(ValueError):
            colleagues.use({"general": "Neha", "hr": "Neha"})
        assert colleagues.name("general") == "Asha"  # a bad set is refused, not half-applied
    finally:
        colleagues.use({})
