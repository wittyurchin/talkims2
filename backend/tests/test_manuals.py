"""The maintenance colleague and its documents. Google File Search is faked: no keys."""

import asyncio

import pytest
from fastapi.testclient import TestClient
from livekit.plugins import google

from talkims import manuals, router
from talkims.agents import primary
from talkims.agents.maintenance import MaintenanceAgent


@pytest.fixture
def store(monkeypatch):
    """A File Search store that only remembers what was uploaded."""
    docs: dict[str, bytes] = {}
    monkeypatch.setattr(manuals, "store", lambda: "fileSearchStores/test")
    monkeypatch.setattr(manuals, "_upload", lambda name, data, mime: docs.update({name: data}))
    return docs


def test_a_machine_problem_routes_to_the_maintenance_colleague(store):
    d = router.Decision(decision="switch", capability="maintenance",
                        intent="diagnose_machine_problem", confidence=0.9)  # fmt: skip
    assert router.policy(router.Route(d, 0.4), "general").capability == "maintenance"
    agent = primary.colleague("maintenance", primary.Call(), None, "")
    assert isinstance(agent, MaintenanceAgent) and "You are Vikram," in agent.instructions
    search = [t for t in agent.tools if isinstance(t, google.tools.FileSearch)]
    assert search[0].file_search_store_names == ["fileSearchStores/test"]


def test_a_reported_fix_becomes_a_searchable_document(store):
    call = primary.Call(speaker={"name": "Imran Khan"})
    agent = MaintenanceAgent(call)

    async def report() -> str:
        said = await agent.record_fix(
            "Pasting 1", "Cartons opening.", "Glue wheel dirty.", "Cleaned the glue wheel."
        )
        await next(iter(call.saving))
        return said

    said = asyncio.run(report())
    (name, text), = store.items()  # fmt: skip
    assert said == "Recorded." and name.endswith("-pasting-1.md")
    assert "Fix: Cleaned the glue wheel." in text.decode() and "Imran Khan" in text.decode()


@pytest.fixture
def api(store, monkeypatch):
    """The API with the manuals guard answered by a role: api.role = "admin" and so on."""
    from talkims.identity import service
    from talkims.main import app
    from talkims.routes import manuals as routes

    monkeypatch.setattr(manuals, "documents", lambda: [{"name": n} for n in store])
    monkeypatch.setattr(manuals, "remove", lambda document_id: None)

    def guard():
        if api.role is None:
            raise service.AuthError(401, "not_signed_in", "Sign in.")
        if "manuals.manage" not in service.PERMISSIONS[api.role]:
            raise service.AuthError(403, "forbidden", "No.")

    app.dependency_overrides[routes._manager] = guard
    api = TestClient(app)
    api.role = "admin"
    yield api
    app.dependency_overrides.clear()


BINARY = {"Content-Type": "application/octet-stream"}


def test_only_documents_can_be_uploaded(api, monkeypatch):
    ok = api.post("/api/manuals?name=press-manual.pdf", content=b"%PDF", headers=BINARY)
    assert ok.status_code == 200 and ok.json() == [{"name": "press-manual.pdf"}]
    assert api.post("/api/manuals?name=virus.exe", content=b"x", headers=BINARY).status_code == 400
    assert api.post("/api/manuals?name=empty.pdf", content=b"", headers=BINARY).status_code == 400
    monkeypatch.setattr(manuals, "MAX_BYTES", 8)
    big = api.post("/api/manuals?name=big.pdf", content=b"123456789", headers=BINARY)
    assert big.status_code == 413 and "big.pdf" not in api.get("/api/manuals").text


def test_only_people_who_manage_manuals_reach_them(api):
    for role, status in [(None, 401), ("site_engineer", 403), ("site_supervisor", 200)]:
        api.role = role
        assert api.get("/api/manuals").status_code == status
        up = api.post("/api/manuals?name=a.pdf", content=b"%PDF", headers=BINARY)
        assert up.status_code == status
        assert api.delete("/api/manuals/abc").status_code == (204 if status == 200 else status)


def test_a_failed_or_stuck_index_is_an_error_not_a_success(api, monkeypatch):
    def stuck(name, data, mime):
        raise manuals.IndexingError("still indexing")

    monkeypatch.setattr(manuals, "_upload", stuck)
    r = api.post("/api/manuals?name=slow.pdf", content=b"%PDF", headers=BINARY)
    assert r.status_code == 502 and "still indexing" in r.json()["detail"]
