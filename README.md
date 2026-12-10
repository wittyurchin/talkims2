# TalkIMS

A voice-first AI operating interface for an organisation. Employees talk to it from a mobile browser.

Architecture: [docs/architecture/TalkIMS-Architecture-Blueprint.md](docs/architecture/TalkIMS-Architecture-Blueprint.md) (v0.3, frozen for the PoC).

## Current phase: P1, voice connection

```
Mobile browser ──WebRTC──► LiveKit Cloud ──► TalkIMS agent worker (LiveKit Agents)
      ▲                                        STT (Sarvam saaras:v4) → LLM → TTS (Sarvam bulbul:v4-flash)
      └──── /api/voice/session (TalkIMS API: short-lived room token + server-chosen agent dispatch)
```

What P1 does **not** include: sign-in, voice identification, specialists, business tools, the mock ERP. P1 sessions are **anonymous guests**. The token says so, and the agent says so.

## Layout

| Path | Process | Purpose |
|---|---|---|
| `backend/src/talkims/main.py` | api | FastAPI: `GET /api/health`, `POST /api/voice/session` |
| `backend/src/talkims/agent_worker.py` | agent-worker | LiveKit Agents worker: explicit dispatch, one `AgentSession` per room |
| `backend/src/talkims/agents/` | agent-worker | Primary agent, provider factory (STT/TTS/LLM from config) |
| `backend/src/talkims/identity/room_tokens.py` | api | Room-scoped token with embedded agent dispatch |
| `backend/src/talkims/platform/config.py` | both | Environment settings and validation |
| `apps/web/` | web | React + Vite mobile-first client (`livekit-client`) |
| `deploy/docker-compose.yml` | — | api, agent-worker and web containers (LiveKit is Cloud) |

## Setup

1. Create a LiveKit Cloud project and an API key/secret pair.
2. Get a Sarvam API key, and a Google Gemini API key (or an Anthropic key).
3. Copy the env template and fill it in:

```bash
cp .env.example .env
```

## Run with Docker Compose

```bash
docker compose -f deploy/docker-compose.yml --env-file .env up --build
```

Open https://localhost:5173 and accept the self-signed certificate. From a phone on the same network, use https://<your-computer-LAN-IP>:5173 instead. Set `TALKIMS_ACCESS_CODE` before exposing the app on a LAN.

## Run without Docker (three terminals)

```bash
cd backend && uv sync && uv run uvicorn talkims.main:app --reload --port 8000
```

```bash
cd backend && uv run python -m livekit.agents download-files && uv run python -m talkims.agent_worker dev
```

```bash
cd apps/web && npm install && VITE_HTTPS=1 npm run dev
```

## Tests

```bash
cd backend && uv run pytest -q && uv run ruff check src tests
```

```bash
cd apps/web && npm run build && npm run lint
```

## Security notes (P1)

- **Secrets stay on the server.** LiveKit, Sarvam and LLM keys are read only by the api and worker processes. The browser receives only a room token.
- **Room tokens are short-lived and narrowly scoped:**
  - valid for 120 s by default;
  - one room only;
  - microphone publish only;
  - no admin, create or list grants.
- **Only the intended agent is dispatched.** The token's signed room configuration names the agent, so the client can't change it. The worker also rejects jobs whose dispatch metadata it doesn't recognise.
- **No identity is trusted from the client.** Identities are random `anon-…` values with `talkims.auth=anonymous`.
- **Session recording to LiveKit Cloud is ON in development** (`TALKIMS_SESSION_RECORDING=true`): audio, transcript, traces (including LLM input and output) and logs are uploaded to the LiveKit Cloud project. Set it to `false` before real users or real data.
- **The token endpoint is rate-limited** to 10 requests per minute per client. It can also be gated by `TALKIMS_ACCESS_CODE`.
