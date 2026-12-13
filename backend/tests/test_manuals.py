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


def test_only_documents_can_be_uploaded(store, monkeypatch):
    from talkims.main import app

    monkeypatch.setattr(manuals, "documents", lambda: [{"name": n} for n in store])
    api = TestClient(app)
    binary = {"Content-Type": "application/octet-stream"}
    ok = api.post("/api/manuals?name=press-manual.pdf", content=b"%PDF", headers=binary)
    assert ok.status_code == 200 and ok.json() == [{"name": "press-manual.pdf"}]
    assert api.post("/api/manuals?name=virus.exe", content=b"x", headers=binary).status_code == 400
    assert api.post("/api/manuals?name=empty.pdf", content=b"", headers=binary).status_code in (
        400,
        422,
    )  # noqa: E501
