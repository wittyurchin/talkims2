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
| `backend/src/talkims/main.py` | api | FastAPI app: middleware, and every router from `routes/` |
| `backend/src/talkims/routes/` | api | HTTP endpoints, one file per feature (health, voice session, identity, voices, conversations) |
| `backend/src/talkims/models/` | api | Database tables, one file per feature |
| `backend/src/talkims/agent_worker.py` | agent-worker | LiveKit Agents worker: explicit dispatch, one `AgentSession` per room |
| `backend/src/talkims/agents/` | agent-worker | The colleagues (general, inventory, HR, maintenance), provider factory (STT/TTS/LLM from config) |
| `backend/src/talkims/colleagues.py`, `router.py` | agent-worker | Colleague names and roles; the router that decides who answers each turn |
| `backend/src/talkims/identity/` | api | PIN login and sessions (`service.py`), room tokens, seed data ([Identity](#identity-employee-sign-in)) |
| `backend/src/talkims/voiceid.py` | api | Voice matching |
| `backend/src/talkims/horilla.py` | agent-worker | Signing in to Horilla HR as an employee; horilla-mcp called as them |
| `deploy/horilla/` | — | Horilla HR, horilla-mcp and the demo HR data (`seed.py`); UI on port 8092 |
| `backend/src/talkims/inventree.py`, `inventree_seed.py` | agent-worker | InvenTree REST calls; the demo company loaded into InvenTree (`python -m talkims.inventree_seed`) |
| `deploy/inventree/` | — | InvenTree with its MCP plugin, one container (UI and API on port 8090) |
| `backend/migrations/` | — | Alembic migrations (PostgreSQL) |
| `apps/web/src/auth/` | web | Employee picker, PIN keypad, signed-in bar |
| `backend/src/talkims/platform/config.py` | both | Environment settings and validation |
| `apps/web/` | web | React + Vite mobile-first client (`livekit-client`) |
| `deploy/docker-compose.yml` | — | api, agent-worker and web containers (LiveKit is Cloud) |
| `deploy/deploy.sh` | — | deploys everything to one Google Cloud VM (`compose.server.yml`, Caddy for HTTPS) |

## Setup

1. Create a LiveKit Cloud project and an API key/secret pair.
2. Get a Sarvam API key (speech, and the default language model). A Google Gemini API key is only needed to choose Gemini on the Setup tab.
3. Copy the env template and fill it in:

```bash
cp .env.example .env
```

## Run with Docker Compose

```bash
docker compose -f deploy/inventree/docker-compose.yml up -d --build
docker compose -f deploy/horilla/docker-compose.yml up -d
docker compose -f deploy/docker-compose.yml --env-file .env up --build
```

Open https://localhost:5173 and accept the self-signed certificate. From a phone on the same network, use https://<your-computer-LAN-IP>:5173 instead. Set `TALKIMS_ACCESS_CODE` before exposing the app on a LAN.

## Deploy to a server

`deploy/deploy.sh` puts the whole app on one Google Compute Engine VM in the `procurable-dev` project. The VM is an e2-medium (2 shared vCPU, 4 GB, plus a 4 GB swap file) in Mumbai, running Docker Compose. Run it from the repo root with the same `.env`; re-run it to ship new code:

```bash
deploy/deploy.sh
```

- **First run:** creates a static IP, a firewall rule for ports 80 and 443, and the VM, then installs Docker and adds the swap file on the VM.
- **Every run:**
  - copies the working tree to the VM (ignored files such as `.env` are never copied; the server gets its own env file);
  - writes the server's env;
  - runs `docker compose -f deploy/compose.server.yml build`, then `up -d`: only services whose image changed restart.
- **The app is served at `https://<ip>.sslip.io`.** Caddy gets a Let's Encrypt certificate for that name, so no domain is needed. Phones need HTTPS for the microphone.
- **Horilla HR runs on the VM too, at `https://hr.<ip>.sslip.io`.** Sign in as `acm-001` (Priya) with `HORILLA_PASSWORD` from `.env.deploy`.
- **InvenTree runs on the VM too, at `https://inventree.<ip>.sslip.io`.** Sign in as `talkims` with `INVENTREE_PASSWORD` from `.env.deploy`; the seed job fills it on first start.
- **Access code, database password, InvenTree and Horilla passwords, MCP token:** generated on the first run into `.env.deploy` (gitignored) in the main checkout, which every worktree uses. Share the access code with demo users. If that file is missing while the VM exists, `deploy.sh` stops instead of making new secrets.
- **Agent name:** the server worker uses its own, `talkims-agent-talkims`, so local dev workers never take its calls.
- **Overrides:** `PROJECT`, `ZONE`, `VM` and `MACHINE`. The e2-medium idles at about 3 GB, and its shared CPU can make voice stutter. InvenTree comes back in under a minute after a restart, but takes 6+ minutes after a deploy that changes its image. For a live demo, resize to `c3-standard-4` (stop the VM, `gcloud compute instances set-machine-type`, start it).

Logs: `gcloud compute ssh talkims --zone asia-south1-b --project procurable-dev --command "cd /opt/talkims && sudo docker compose -f deploy/compose.server.yml logs -f"`.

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

Identity tests use a throwaway database on local PostgreSQL and are skipped if it isn't reachable.

```bash
cd apps/web && npm run build && npm run lint
```

## Identity: employee sign-in

Pick your name, enter a 6-digit PIN on the keypad. Talking never needs sign-in (product.md: hands-free floor workers). The voice says who is speaking, and writes (leave, material requests) ask for this PIN in the conversation. Today it is said aloud; typing it on the keypad during a call is not built yet.

```bash
cd backend && uv run python -m talkims.identity.seed
```

This creates this worktree's own database (`TALKIMS_DATABASE_NAME`, default named after the checkout, on local PostgreSQL), migrates it, and seeds the demo organisation, **Rachit Packaging**, a printed-carton maker in Bhopal (sites: Govindpura Plant and Bhopal Office). If InvenTree is running, it loads the company's inventory there too. Demo PINs: Priya Nair (admin) `481537`, Ravi Kumar `602948`, Meera Iyer `735160`, Sanjay Patel `518273`. Kavita Rao is inactive. The seed fills only an empty database: one seeded before Rachit Packaging (Acme Infra) keeps its old data, so drop it (`dropdb <name>`) and run the seed again.

- **API** (`/api/identity`): `GET /employees`, `POST /login`, `POST /refresh`, `GET /me`, `POST /logout`, `POST /employees/{id}/pin` (needs `identity.pin.reset`).
- **Security basics:** PINs hashed with Argon2id; 5 wrong PINs lock the employee for 15 minutes; tokens stored only as SHA-256 hashes; access token 15 min, session 12 h; signing in on a device signs out the previous employee there. Permissions per role live in `identity/service.py` and are checked in backend code.
- **For the voice worker (next step):** `/api/voice/session` will pass the session's access token in the agent dispatch metadata; the worker calls `GET /api/identity/me` with it to get the employee, organisation, site, roles and permissions.

## People: onboarding an employee everywhere at once

The **People** tab (sign in as an admin, e.g. Priya) adds an employee in one step: name, role, site and their 6-digit PIN. They get the next code (`ACM-006`), and the same code is their login in InvenTree (group "Employees": view only) and Horilla HR (an employee reporting to Priya, with the full year's leave), password `HORILLA_PASSWORD`. Each person shows where they have an account; **Create missing accounts** retries if InvenTree or Horilla was down, and fills in the seeded people's InvenTree logins, which the seed doesn't make. **Remove** deletes them from TalkIMS and switches their InvenTree and Horilla logins off (their records there stay). Then record their voice on the Voices tab.

- API: `/api/people` (`GET`, `POST`, `POST /{id}/accounts`, `DELETE /{id}`), admin only (`people.manage`, checked in backend code).
- Horilla's REST API can't create employees, so `deploy/horilla/accounts.py` (service `horilla-accounts`, port 9002, bearer `HORILLA_MCP_TOKEN`) does it inside the Horilla image, like its seed. Start it locally with `docker compose -f deploy/horilla/docker-compose.yml up -d horilla-accounts`.
- Tests: `tests/test_people.py` (admin only; added even when the other systems are down; with InvenTree and Horilla running: her logins work in both, Shruti reads her leave over MCP, removal switches them off).

## Voices: recognising who is speaking

The **Voices** tab enrols voice samples per employee (people are added on the People tab) (record, play back, delete, tag the language) and has a **Who is this?** test that ranks everyone by similarity, with adjustable threshold and gap. During a call the agent compares the caller's voice with the enrolled samples and, on a clear match, greets them by name; the Talk tab shows "Recognised: name (score)". This is familiarity, not sign-in: a match never unlocks anything, and an unclear match means no name.

- Model: WeSpeaker ResNet34 via sherpa-onnx, on the CPU. The 26 MB model downloads to `backend/models/` on first use (the Docker image includes it).
- Samples (audio + voiceprint) live in this worktree's database; the agent asks the api (`/api/voices/identify`) and never touches the database.
- Every call is stored line by line in `conversation_lines` (caller and agent, with the recognised employee); `GET /api/conversations` returns the latest calls.
- Tested on macOS synthetic voices, including English to Hinglish and Hindi to English (about 0.8 for the right person, at most 0.32 for others). Real voices need testing in the Voices tab.

## Inventory and production: stock, material requests and build orders (InvenTree over MCP)

The inventory lives in [InvenTree](https://inventree.org), the open-source inventory system. Ask about stock, materials or products and the router hands the turn to Ravi, the inventory colleague (`backend/src/talkims/agents/inventory.py`). It reads through InvenTree's official MCP plugin, exposing 6 of its 56 tools (`list_parts`, `list_locations`, `list_stock_items`, `list_purchase_orders`, `list_build_orders`, `list_build_lines`), each trimmed to the fields a spoken answer needs. It writes with two tools of its own, since the plugin is read-only, through InvenTree's REST API: a material request (a purchase order to the item's supplier) and a production report on a build order.

Start InvenTree (once; shared by every worktree) and load the demo company:

```bash
docker compose -f deploy/inventree/docker-compose.yml up -d --build
uv run --directory backend python -m talkims.inventree_seed
```

(`python -m talkims.identity.seed` loads it too when InvenTree is running; so does the VM's seed job.) The UI is at http://localhost:8090 (`talkims` / `talkims-demo`): **Purchasing → Purchase Orders** shows the requests the agent raised, **Manufacturing → Build Orders** the production it reported.

Try: "How much magenta ink do we have?" (6 kg, below its 10 kg minimum), "Syahi kitni bachi hai?", "What's running low?", "Half kg cake box kitne ready hain?", then "Order 25 kg of magenta ink", confirm with "yes", say your PIN (Ravi: 602948), and ask "What's the status of that request?".

The floor worker's day: "Aaj kya banana hai?" (the build orders due soonest, with quantity, made so far and status), "How much material does the thali jacket order need?" (750 sheets of FBB Board 29x36; 2,400 in stock), "What does the Olflex INFRA order need?" (2,500 sheets of FBB Board 31x41, only 800 in stock: short). At the end of the shift: "On the thali jacket order I made 2,000 jackets, 40 wasted, 260 sheets used", confirm, say your PIN.

- Demo data (`inventree_seed.py`, built from the company's real customer POs and SKU/BOM sheets, with errors corrected): 27 raw materials (FBB board, kraft and duplex reels, inks, chemicals) with their suppliers and prices, 15 finished cartons with bills of materials, stock in four stores (Paper Godown, Ink & Chemical Store, Finished Goods Store, Dispatch Bay), the customers' POs as sales orders, build orders and restock purchase orders. The docstring lists what was corrected or invented.
- A request is a purchase order (PO-0005, …) with status Pending, to the item's preferred supplier at its price, delivered to the item's store. Its description names the item, quantity, store and the recognised caller (context only, not verified). The agent uses one InvenTree service account; employees aren't InvenTree users.
- A production report (`report_production`) starts the build order if it was Pending (status Production), takes the raw material used out of the stores (the amount said, or the bill of materials' amount for the pieces made and wasted), puts the good pieces into the Finished Goods Store, records the wastage as rejected stock, and completes the order once its quantity is made. Reports add up over shifts. It changes the seeded build order: there is no undo short of reloading InvenTree's data.
- Tests: `tests/test_inventory.py` (the MCP tools on the demo stock, plus real-LLM conversations: one raises a real purchase order and deletes it, one reports production on a build order of its own and undoes it). Skipped when InvenTree isn't running. Voice end to end: `lk agent simulate audio --agent-name talkims-agent-<worktree> --scenarios simulations/inventory.yaml`.

## HR: leave balance and leave requests (Horilla HR over MCP)

Leave lives in [Horilla HR](https://github.com/horilla-opensource/horilla), an open-source HRMS. Ask about leave and the router hands the turn to Shruti, the HR colleague (`backend/src/talkims/agents/hr.py`). It reads through [horilla-mcp](https://github.com/ByTusharGarg/horilla-mcp) (`get_my_leave_balance`, `list_my_leave_requests`, `list_holidays`), each call made **as the employee speaking**. The worker signs in to Horilla as them (their employee code, e.g. `acm-002`, and the demo password) and sends that token with every tool call (horilla-mcp's delegated mode). So everyone, in calls at the same time, hears their own leave.

Start Horilla (once; shared by every worktree). The first boot migrates for about 4 minutes, then `horilla-seed` adds the company, the demo employees (reporting to Priya), leave types, weekends, holidays, balances and past requests:

```bash
docker compose -f deploy/horilla/docker-compose.yml up -d
```

The UI is at http://localhost:8092. Sign in as `acm-001` / `talkims-demo` (Priya, HR admin) to approve requests under **Leave → Requests**. Each employee signs in with their own code.

- **Who:** the recognised voice is enough to read. Without a match, the agent asks for the employee's name and PIN.
- **Writes need the PIN:** after the employee confirms the summary, the agent asks for their 6-digit PIN (the same as the sign-in PIN). `confirm_pin` checks it with the api (`/api/identity/login`, with its lockout). `apply_for_leave` refuses without it, in code, and only then calls horilla-mcp's `apply_leave`, which the LLM never sees.
- **Approval:** a request waits for the manager. Approve it in Horilla, and "what's the status?" says approved.

Try: "How many leaves do I have left?" (Ravi: 9 casual, 8 sick, 12 earned, with 5 earned days waiting for approval), then "I need casual leave next Monday and Tuesday for a family function", "yes", your PIN, and "What's the status of my last leave request?".

- Demo data: `deploy/horilla/seed.py` covers the people in `identity/seed.py`. People added on the People tab get their Horilla account then.
- Tests: `tests/test_hr.py` (horilla-mcp answering as two employees at once, plus a real-LLM conversation: balance, apply, wrong then right PIN, status, then an inventory question). It deletes the request it makes and is skipped when Horilla isn't running. Voice end to end: `lk agent simulate audio --agent-name talkims-agent-<worktree> --scenarios simulations/hr.yaml`.

## Maintenance: machine problems answered from the plant's documents (Gemini File Search)

**Vikram** (`maintenance`) answers "the machine stopped / the cartons are opening / bubbles under the film" from the plant's own documents, and nothing else: safety step first, then the likely cause and first check, then what fixed it last time.

- The documents (manuals, troubleshooting guides, breakdown logs) live in a [Gemini File Search](https://ai.google.dev/gemini-api/docs/file-search) store, `TALKIMS_MANUALS_STORE` (default `talkims-manuals`, created on first use, under `GOOGLE_API_KEY`). Google chunks, embeds and indexes each upload; there is no vector database or retrieval code here (`backend/src/talkims/manuals.py`).
- The store is a built-in tool of Vikram's Gemini request (`agents/maintenance.py`), so the search happens inside the request that writes the reply. It needs `TALKIMS_LLM_PROVIDER=google`.
- **Manuals tab**: upload (PDF, Word, text, Markdown; up to 20 MB), list and delete documents (`/api/manuals`). Sign in first as an administrator or production supervisor (the `manuals.manage` permission): Priya Nair or Ravi Kumar in the demo.
- When someone says a problem is fixed, Vikram records the cause and fix as a new document (`record_fix`), so the next person with that problem hears it. It is searchable a few seconds later.
- Demo documents for the carton plant: `cd backend && uv run python -m talkims.manuals manuals/*.md` (once per store).
- Try: "Punching machine achanak ruk gayi, zor se awaaz aayi, motor 17 amp le raha hai", "Pasting 1 pe carton glue flap se khul rahe hain", "Lamination pe film ke neeche bubbles aa rahe hain", "Press 1 pe double sheet aa rahi hai", then "theek ho gaya, glue wheel saaf kiya".
- Tests: `tests/test_manuals.py` (routing, the recorded fix, upload checks; File Search is faked).

## Colleagues and routing: Maya, Ravi, Shruti, Vikram

TalkIMS is a team of AI colleagues, one per capability: **Maya** (`general`: greetings, what the team can do, clarifying, and saying honestly what isn't available), **Ravi** (`inventory`), **Shruti** (`hr`) and **Vikram** (`maintenance`). Each has their own voice (`agent_voices.py`, keyed by capability). Rename them on the **Setup** tab (admin; saved with the organisation, used from the next call: the worker reads `/api/setup` when a call starts), or per deployment with `TALKIMS_COLLEAGUES`, e.g. `{"hr": {"name": "Priya"}}`; names are presentation only. The Setup tab also links to InvenTree and Horilla HR (`INVENTREE_SITE_URL`, `HORILLA_SITE_URL`; the server sets both from its address).

**Who answers each turn** is decided by the router (`backend/src/talkims/router.py`), not by the colleagues and not by matching names:
- At the end of every spoken turn, a small LLM (`TALKIMS_ROUTER_MODEL`; by default Gemma 4 on Sarvam, or `gemini-3.5-flash-lite` when the chosen model is Gemini; no thinking, JSON schema output) reads the latest message, the last few lines of the call, who is talking and their task state, and returns `{decision: continue|switch|clarify|unsupported, capability, intent, confidence, reason}`. It runs at the same time as voice recognition.
- Plain code (`router.policy`) acts on it: continue stays; a switch hands the turn straight to that colleague (LiveKit `update_agent`, no hop through Maya); clarify, unsupported and switches below 0.6 confidence go to Maya with an instruction. An invalid, failed or slow (`TALKIMS_ROUTER_TIMEOUT_SECONDS`, 1.5 s) decision means: stay.
- Task state (`idle`, `in_progress`, `awaiting_reply`, `completed`) comes from the conversation: a colleague's reply ending in a question means the next turn is likely its answer, so "yes, submit it" stays with Shruti.
- The router never runs tools and never sees identity: it only picks who answers.

Every turn logs one `route <from>: '<text>' -> <to> (<decision>/<intent> <confidence>, <seconds>)` line, and the Talk page's response-time breakdown shows the routing time.

- Tests: `tests/test_routing.py` (schema, policy, failures, handoffs; plus a real-LLM Hinglish/Hindi conversation). Voice: `simulations/colleagues.yaml`.
- Benchmark: `backend/benchmarks/routing/` — `test.jsonl` (173 turns, written and labelled without seeing the router), `speech.py` (speaks them with Sarvam TTS and transcribes them with the worker's STT settings into `stt.jsonl`), `run.py` (router vs the old handoff design, `results.json`). Files named `@heldout` are the first, untouched run; after it, the colleagues' descriptions gained the reference formats (a miss seen in that run), so the later run is no longer held out. The benchmark turns were written for the earlier demo data (cement at Pune Site, MR-/LR- references), before inventory and HR moved to InvenTree and Horilla.

## LLM: choosing the model

An admin picks the language model on the **Setup** tab: Gemma 4 (the default) or Sarvam 105B, both hosted by Sarvam, or Gemini 4 Hydrogen. The worker reads the choice from `/api/setup` when a call starts, so it applies from the next call. The list is `backend/src/talkims/llm_models.py`. The router uses the same provider, so a call on a Sarvam-hosted model needs no Google key.

## LLM: prompt caching

Every request resends the colleague's instructions, tool definitions and the whole call so far, so input tokens are most of the LLM cost. Both providers bill a request's unchanged start (prefix) at a cached rate, so a colleague's **instructions and tool list never change mid-call**. Anything that changes goes in the history as a system message: who is speaking (`primary.py`, `_recognise`, and on a handoff) and the router's notes. `end_call` is listed on every request, `on_enter` too (`ending.py`).
- **Gemini** (`TALKIMS_LLM_PROVIDER=google`): implicit caching, automatic, no setting. Cached input costs 5% of the normal rate on Gemini 4 and 10% on 3.5 Flash-Lite. Gemini 4 needs at least 4,096 input tokens, always bills the last ~2,050 tokens at the full rate, and only moves its cached point forward once a call has grown by 2,050+ tokens. Explicit caching (`cachedContents`) isn't available on Gemini 4, and isn't needed. The usage field is `cached_content_token_count`.
- **Sarvam** (`TALKIMS_LLM_PROVIDER=sarvam`, e.g. `sarvam-105b`): automatic prefix caching. Each call sends one `x-session-affinity` id (`providers.py`), so its requests reach the server that holds its cache. Cached input costs ₹0.25/M vs ₹10/M. The usage field is `prompt_tokens_details.cached_tokens`.

## Barge-in testing

Interruption is tested with LiveKit's own tooling. The only custom code is the timing
probe described below.

| Case | Tool |
|---|---|
| Hard interruption, Hindi interruption, correction ("nahi, mera matlab..."), long-response interruption, backchannels ("hmm", "haan"), background speech | **LiveKit audio simulations**, [backend/simulations/bargein.yaml](backend/simulations/bargein.yaml) |
| Greeting interruption (the simulator waits for the greeting to end), Stop button, loudspeaker echo, phones | Manual, in the web app with `?bargein=1`, or in the Agent Console in the LiveKit Cloud dashboard |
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

**Interruption mode**

The default is `TALKIMS_INTERRUPT_MODE=adaptive`, LiveKit's adaptive interruption model. It ignores backchannels ("hmm", "haan") and accepts clear interruptions about 50 ms sooner than VAD mode. It runs on LiveKit Cloud:

- An agent deployed to LiveKit Cloud uses it for free.
- A local or self-hosted worker draws on the project's allowance. On the free Build plan that allowance is a hard cap, about 45 checks a minute, and the agent makes one check every 100 ms while the caller talks over it.

When the model is unavailable or over quota, the SDK logs `falling back to VAD-based interruption` and the session continues in VAD mode. VAD mode cannot tell "hmm" from a real interruption, so the agent instructions tell it to continue its answer, not restart it, after an acknowledgement.

Agent audio after an interruption: the worker discards its queued audio within one frame of pausing. Any audio the caller still hears after that is network and client buffering, not worker queueing.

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
