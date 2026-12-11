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
| `backend/src/talkims/identity/` | api | Organisations, sites, employees, roles, PINs, devices, sessions ([Identity](#identity-employee-sign-in)) |
| `backend/src/talkims/policy/` | api | Permission catalogue, role → permission mappings, `authorize` / `enforce` |
| `backend/src/talkims/audit/` | api | Append-only audit log |
| `backend/migrations/` | — | Alembic migrations (PostgreSQL) |
| `apps/web/src/auth/` | web | Device registration, employee picker, PIN keypad, identity bar |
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
cd backend && uv run pytest -q && uv run ruff check src tests migrations
```

Identity integration tests need a PostgreSQL server where the user may `CREATE DATABASE`: the local server by default, or whatever `PGHOST`/`PGUSER`/`PGPASSWORD` name. Each run creates and drops a throwaway `talkims_test_*` database. Without a reachable server those tests are skipped.

```bash
cd apps/web && npm run build && npm run lint
```

## Identity: employee sign-in

Employees pick their name on a **registered device** and enter a **6-digit PIN** on an on-screen keypad. Voice sessions are **not linked** to the sign-in yet: they still run as guests. The contract for that next step is in [docs/architecture/identity-session-contract.md](docs/architecture/identity-session-contract.md).

**One database per checkout.** `TALKIMS_DATABASE_NAME` names the database (just a name, not a URL). It defaults to a name derived from the checkout, e.g. `talkims_talkims_identity_auth_739cf8_d7c2a5`, on the local PostgreSQL (16+). The server and login come from the standard `PGHOST`/`PGPORT`/`PGUSER`/`PGPASSWORD` variables. Every git worktree therefore has its own data. `talkims.platform.dbsetup` creates that database if it is missing and migrates it; `talkims.identity.seed` fills it. Docker Compose runs its own `postgres` and migrates automatically; use a separate project (`-p`) per worktree.

```bash
cd backend && uv run python -m talkims.platform.dbsetup && uv run python -m talkims.identity.seed
```

The seed creates the fictional **Acme Infra Pvt Ltd** (3 sites, 5 roles, 7 employees; one is inactive). It prints a **device registration code** and a one-time **PIN setup code** per employee. In the web app, tap **Register** and enter the device code. Then pick an employee, enter their setup code, and choose a PIN. Re-running the seed issues fresh codes and keeps existing data.

| Employee | Role | Can |
|---|---|---|
| Priya Nair (ACM-001) | admin, HR manager | all identity administration |
| Ravi Kumar (ACM-002) | site supervisor, Pune | reset PINs, list staff, register devices at Pune |
| Arjun Mehta (ACM-004) | site supervisor, Chakan | same, at Chakan |
| Meera Iyer, Deepak Singh, Sanjay Patel | engineers, accounts | sign in only |

**API.**
- Browser: `/api/identity/{devices/register, device, employees, login, pin/setup, session, session/refresh, session/activity, logout}`.
- Administration, permission-checked: `/api/identity/admin/{employees, employees/{id}/pin-reset, employees/{id}/status, employees/{id}/sessions/revoke, device-codes}`.
- Worker only: `/internal/identity/*`. The web proxy does not forward it.

**Security model.**
- **PINs:** Argon2id (RFC 9106 parameters), plus an optional server-side pepper (`TALKIMS_PIN_PEPPER`, strongly recommended). Plaintext PINs are never stored, logged or audited. Weak PINs (`111111`, `123456`) are rejected.
- **Lockout:** 5 wrong PINs lock the employee for 15 minutes, and each consecutive lockout doubles that (24 h cap). 10 failures from one device lock the device. Both counters are persisted and row-locked, so they hold across restarts and concurrent requests.
- **Sessions:**
  - A session is bound to one employee and one device. Signing in on a device ends that device's previous session (switch user).
  - The access token (5 min) is kept in memory by the page. The refresh token and device credential are `HttpOnly`, `Secure`, `SameSite=Strict` cookies. Only token digests are stored.
  - The refresh token rotates on every use. Replaying an old one ends the session.
  - Shared devices: 3-minute idle timeout, 30-minute absolute limit. Personal devices: 30 minutes and 12 hours.
  - All session state is in PostgreSQL, so an api restart signs nobody out.
- **Permissions** are checked in backend code (`talkims.policy`) against roles loaded from the database on every request, with `self` / `site` / `all` scopes. Denials are audited.
- **Audit:** `audit_events` is append-only (a database trigger rejects `UPDATE` and `DELETE`).

## Barge-in testing

Interruption is tested with LiveKit's own tooling. The only custom code is the timing
probe described below.

| Case | Tool |
|---|---|
| Hard interruption, Hindi interruption, correction ("nahi, mera matlab..."), greeting interruption, long-response interruption, backchannels ("hmm", "haan"), background speech | **LiveKit audio simulations**, [backend/simulations/bargein.yaml](backend/simulations/bargein.yaml) |
| Stop button, loudspeaker echo, phones | Manual, in the web app with `?bargein=1`, or in the Agent Console in the LiveKit Cloud dashboard |
| Job acceptance, Stop handler, probe logic | `pytest` ([backend/tests/test_bargein.py](backend/tests/test_bargein.py)) |

**Simulations**

Simulations need the LiveKit CLI v2.20.2 or later (signed in to the project) and Agent observability turned on in the LiveKit Cloud project. Runs are billed per audio turn. Keep the worker running, then from `backend/`:

```bash
lk agent simulate audio --agent-name talkims-agent --scenarios simulations/bargein.yaml --samples 3
```

```bash
lk agent simulate audio --agent-name talkims-agent --scenarios simulations/bargein.yaml --samples 3 --background-noise --low-quality-microphone
```

Use the default `general` simulator. `usim-v1` never interrupts. Results, including false interruptions and the turn-taking score, are in the dashboard under Simulations, or via `lk agent simulate view <run-id>`.

**Latency (T0–T5)**

Set `TALKIMS_BARGEIN_DIAGNOSTICS=true` for the worker and open the web app with `?bargein=1`. Every interruption then prints one row to the browser console, and `window.__talkimsBargeIn` holds them all. The timings come from public LiveKit session events (`user_state_changed`, `agent_state_changed`, `overlapping_speech`, `agent_false_interruption`, and the audio output's `playback_finished`):

| Mark | Meaning | Source |
|---|---|---|
| T0 | User speech onset (backdated by the VAD) | `user_state_changed.speech_timestamp` |
| T1 | VAD detects user speech while the agent speaks | `user_state_changed.created_at` |
| T2 | Interruption accepted | Pause (VAD mode), `overlapping_speech` (adaptive mode), or Stop RPC received |
| T3 / T4 | Speech paused or cancelled; audio stops being fed to the track | `agent_state_changed` → listening, `playback_finished(interrupted)` |
| T5 | Audible silence in the browser | Loudness of the decoded agent track (`bargeinMeter.ts`) |

Worker and browser times are joined on the system clock, so run both on one machine or on NTP-synced devices. Tune the behaviour with `TALKIMS_INTERRUPT_MODE` (`vad` or `adaptive`), `TALKIMS_INTERRUPT_MIN_SPEECH_SECONDS`, `TALKIMS_INTERRUPT_MIN_WORDS`, `TALKIMS_FALSE_INTERRUPTION_TIMEOUT_SECONDS` and `TALKIMS_AEC_WARMUP_SECONDS`.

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
