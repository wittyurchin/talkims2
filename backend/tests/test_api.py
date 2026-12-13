import json
from datetime import UTC, datetime

import pytest
from conftest import TEST_ENV
from fastapi.testclient import TestClient
from livekit import api


@pytest.fixture
def client():
    from talkims import main
    from talkims.routes import voice_session

    voice_session._token_limiter = voice_session._RateLimiter(max_requests=10, window_seconds=60)
    app = main.create_app()
    with TestClient(app) as c:
        yield c


def _decode(token: str) -> api.access_token.Claims:
    verifier = api.TokenVerifier(TEST_ENV["LIVEKIT_API_KEY"], TEST_ENV["LIVEKIT_API_SECRET"])
    return verifier.verify(token)


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["agent_name"] == "talkims-agent-test"
    assert body["access_code_required"] is False
    assert TEST_ENV["LIVEKIT_API_SECRET"] not in r.text
    assert TEST_ENV["LIVEKIT_API_KEY"] not in r.text


def test_voice_session_issues_scoped_short_lived_token(client):
    r = client.post("/api/voice/session")
    assert r.status_code == 200
    body = r.json()
    assert body["authenticated"] is False
    assert body["server_url"] == TEST_ENV["LIVEKIT_URL"]
    assert TEST_ENV["LIVEKIT_API_SECRET"] not in r.text

    claims = _decode(body["participant_token"])
    assert claims.identity == body["participant_identity"]
    assert claims.identity.startswith("anon-")
    assert claims.attributes == {"talkims.auth": "anonymous"}

    grants = claims.video
    assert grants.room_join is True
    assert grants.room == body["room_name"]
    assert grants.can_publish_sources == ["microphone"]
    assert not grants.room_admin and not grants.room_create and not grants.room_list

    # Server-chosen dispatch: exactly the configured agent, anonymous session kind.
    agents = list(claims.room_config.agents)
    assert [a.agent_name for a in agents] == ["talkims-agent-test"]
    assert json.loads(agents[0].metadata) == {"session_kind": "anonymous_p1"}

    # Short-lived: ~120 s by default.
    jwt_exp = _raw_exp(body["participant_token"])
    remaining = jwt_exp - datetime.now(UTC).timestamp()
    assert 60 < remaining <= 125


def test_each_session_gets_its_own_room_and_identity(client):
    a = client.post("/api/voice/session").json()
    b = client.post("/api/voice/session").json()
    assert a["room_name"] != b["room_name"]
    assert a["participant_identity"] != b["participant_identity"]


def test_client_cannot_choose_agent_or_identity(client):
    r = client.post(
        "/api/voice/session",
        json={"agent_name": "other-agent", "identity": "emp-001", "room_name": "x"},
    )
    assert r.status_code == 200
    claims = _decode(r.json()["participant_token"])
    assert [a.agent_name for a in claims.room_config.agents] == ["talkims-agent-test"]
    assert claims.identity.startswith("anon-")
    assert claims.video.room != "x"


def test_picks_reach_the_agent_with_the_session(client):
    r = client.post("/api/voice/session", json={"agent_voices": {"hr": "ritu", "x": "y"}})
    meta = json.loads(_decode(r.json()["participant_token"]).room_config.agents[0].metadata)
    assert meta["agent_voices"] == {"hr": "ritu"}
    catalogue = client.get("/api/agent-voices").json()
    assert catalogue["agents"] == {
        "general": "aparna", "inventory": "shubh", "hr": "suchitra", "maintenance": "sunny"
    }  # fmt: skip
    assert catalogue["names"] == {
        "general": "Maya", "inventory": "Ravi", "hr": "Shruti", "maintenance": "Vikram"
    }  # fmt: skip
    assert catalogue["people"]["ritu"] == ["en", "hi", "mr"]


def test_access_code_enforced_when_configured(monkeypatch):
    monkeypatch.setenv("TALKIMS_ACCESS_CODE", "letmein")
    from talkims import main

    app = main.create_app()
    with TestClient(app) as c:
        assert c.get("/api/health").json()["access_code_required"] is True
        assert c.post("/api/voice/session").status_code == 401
        wrong = c.post("/api/voice/session", headers={"X-TalkIMS-Access-Code": "nope"})
        assert wrong.status_code == 401
        ok = c.post("/api/voice/session", headers={"X-TalkIMS-Access-Code": "letmein"})
        assert ok.status_code == 200


def test_token_endpoint_is_rate_limited(client):
    codes = [client.post("/api/voice/session").status_code for _ in range(12)]
    assert codes[:10] == [200] * 10
    assert codes[10:] == [429, 429]


def _raw_exp(token: str) -> float:
    import base64

    payload = token.split(".")[1]
    payload += "=" * (-len(payload) % 4)
    return json.loads(base64.urlsafe_b64decode(payload))["exp"]
