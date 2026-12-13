"""The Tests tab's ticks are kept on the server and can be taken back."""

from test_identity import client, db_name  # noqa: F401  (shared fixtures)


def test_ticks_are_kept_and_cleared(client):  # noqa: F811
    tick = lambda key, working: client.post(  # noqa: E731
        "/api/checklist", json={"key": key, "working": working}
    ).status_code
    assert client.get("/api/checklist").json() == []
    assert tick("inv-stock", True) == 204
    assert tick("inv-stock", True) == 204  # ticking twice is fine
    assert tick("hr-balance", True) == 204
    assert sorted(client.get("/api/checklist").json()) == ["hr-balance", "inv-stock"]
    assert tick("inv-stock", False) == 204
    assert client.get("/api/checklist").json() == ["hr-balance"]
