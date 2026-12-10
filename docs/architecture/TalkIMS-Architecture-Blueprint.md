# TalkIMS — Architecture Blueprint (v0.3, for review)

**Status:** Draft for approval · **Date:** 2026-12-10 · **Scope:** Greenfield MVP (Inventory, HR, Accounts) · No code, schemas or API specs.

**v0.3 changes:**
- LiveKit Cloud is mandatory and permanent.
- LiveKit Agents is the agent-execution framework: tools, handoffs and session state. There is no custom agent runtime and no Google ADK.
- Sarvam is an accepted provider.
- Sections 1, 2, 4–6, 9–11 and 13 were updated. Identity, the gateway, confirmations and audit are unchanged in substance.

*(v0.2 removed Azure AI Speech and added the vendor evaluation.)*

### Approved architecture decisions (v0.3)

1. **LiveKit Cloud** for the PoC and all later development, with **LiveKit Agents (Python worker)** and `livekit-client` in the browser. This is a permanent part of the architecture.
2. **LiveKit Agents runs agent execution:** the LLM loop, function tools, handoffs and session conversation state. TalkIMS builds no generic agent runtime and doesn't use Google ADK.
3. **Specialist pattern:** a primary TalkIMS agent hands off to Inventory, HR and Accounts specialist agents inside one session and one worker (section 5).
4. **The TalkIMS execution gateway remains the only path to business systems.** It owns identity and tenant context, permissions, tool validation, confirmations and PendingActions, idempotency, audit and connector selection (section 6).
5. **Providers stay replaceable LiveKit plugins.** Configuration A (Sarvam), B (Gemini Live) and C (ElevenLabs) are evaluated in the PoC. **Sarvam is an accepted provider.** Azure AI services stay excluded from the TalkIMS stack.
6. **Unchanged:** modular monolith, voice ID as a hint with PIN authentication, the mock ERP as a separate service, a canonical connector model, and MCP only behind the gateway.

Labels used in this document: **[A]** = assumption, **[D]** = decision needing review.

---

## 1. Recommended architecture

TalkIMS is a **modular monolith**: one codebase with strict internal modules, deployed as two process roles. The **api** process holds identity, the execution gateway, policy, connectors and audit. The **agent worker** process runs LiveKit Agents and connects to **LiveKit Cloud**. Alongside it are a **mobile-first web client** and a **separately running mock ERP** that stands in for external business systems.

The mock ERP runs as its own process on purpose. It is not a TalkIMS microservice. It is a test double for an *external* system, so the connector boundary gets real network calls, timeouts, foreign IDs and failure modes from day one. Swapping it for ERPNext later is then a change of adapter, not of architecture.

```mermaid
flowchart TB
  subgraph Client["Web client (PWA, mobile-first) — later: Android app"]
    UI[Conversation UI + result cards]
    MIC[livekit-client: mic, push-to-talk, playback]
    PIN[PIN keypad / identity picker]
  end

  LK[[LiveKit Cloud: WebRTC media, rooms, agent dispatch]]

  subgraph Worker["TalkIMS agent worker (LiveKit Agents, Python)"]
    VOICE[AgentSession: STT / LLM / TTS plugins, turn detection]
    AGENTS[Primary agent + Inventory / HR / Accounts specialist agents, built from capability configs]
    HANDLERS[Thin function-tool handlers: gateway client + session credential]
  end

  subgraph Monolith["TalkIMS api process (modular monolith)"]
    VID[voiceid: enrolment, embeddings, matching]
    IDN[identity: tenants, employees, roles, PIN, sessions, devices]
    CONV[conversation: transcript of record, turn and handoff log]
    CAP[capabilities: specialist configs and routing configuration]
    TOOLS[tools: registry + internal execution gateway, PendingActions, idempotency]
    POL[policy: permissions, scopes, redaction, confirmation rules]
    CONN[connectors: domain ports + adapters]
    AUD[audit: append-only business action log]
    PLAT[platform: config, service auth, crypto, telemetry]
  end

  subgraph External["External / replaceable"]
    STT[(STT: Sarvam Saaras / ElevenLabs Scribe)]
    TTS[(TTS: Sarvam Bulbul / ElevenLabs)]
    LLM[(Reasoning LLM: Gemini / Claude — or Gemini Live realtime)]
    MOCK[(Mock ERP service: inventory, HR, accounts)]
    ERP[(Later: ERPNext / Odoo / Tally / MCP servers)]
  end

  DB[(PostgreSQL: TalkIMS data only)]

  MIC <-->|WebRTC audio| LK <-->|WebRTC audio + data| VOICE
  IDN -->|mints room token, dispatches agent with signed session ref| LK
  UI <-->|HTTPS| IDN
  UI -.->|data messages / RPC: cards, Confirm button| VOICE
  PIN -->|HTTPS| IDN
  VOICE --> STT & TTS & LLM
  VOICE --- AGENTS --- HANDLERS
  AGENTS -.built from.-> CAP
  VOICE -->|greeting frames| VID
  VOICE -->|session events| CONV
  VID --> IDN
  HANDLERS -->|authenticated internal gateway API| TOOLS
  TOOLS -->|resolve session| IDN
  TOOLS --> POL
  TOOLS --> CONN
  TOOLS --> AUD
  CONN --> MOCK
  CONN -.later.-> ERP
  IDN & VID & CONV & AUD --> DB
```

### Changes to the suggested layer list, and why

| Suggested layer | Blueprint change | Reason |
|---|---|---|
| 3. Identity & organisation context | Split into **`voiceid`** (probabilistic speaker matching) and **`identity`** (authentication, sessions, directory, roles) | Voice ID gives a *hint*. Authentication gives a *fact*. Keeping them in separate modules means voice matching can't set an authenticated session by accident. |
| 4 & 5. Orchestrator / specialist routing | **LiveKit Agents** runs the agents: a primary agent and specialist agents via native handoffs. Specialists are **declarative configs** in **`capabilities`**, turned into LiveKit `Agent`s by a small factory | Reuse the framework's tool loop and handoffs instead of building a runtime. Adding a domain means adding a config, not infrastructure. |
| 6. Policy, permission, confirmation | **`policy`** is a library called *by the tool gateway* on every call. It is not a pipeline hop the LLM passes through | Enforcement has to sit where execution happens, so nothing can route around it. |
| 7 & 8. Tool registry / integration adapters | **`tools`** (what can be called, and how safely) is separate from **`connectors`** (how a domain operation reaches a system) | One tool can be backed by different systems per tenant. Connectors own a canonical domain model so ERP differences stay out of prompts. |
| 2. Voice processing & session management | **LiveKit Cloud + LiveKit Agents worker** handle transport, STT/TTS, turn detection and interruptions. Authenticated sessions stay in `identity` | A proven realtime platform. Identity is never delegated to it. |
| 9. Storage & audit | **`audit`** is its own module with an append-only contract. Conversation records belong to `conversation` | Audit has different retention, immutability and access rules from transcripts. |

---

## 2. Component responsibilities and boundaries

| Module | Owns | Must not |
|---|---|---|
| **Web client** | `livekit-client` room connection (WebRTC), mic capture, push-to-talk, playback, barge-in (tap to interrupt), transcript and result cards, on-screen PIN keypad, identity picker, Confirm/Cancel buttons | Hold business logic or permissions. Store tokens beyond the session policy. Speak or transcribe PINs. |
| **agents** (agent worker process) | LiveKit `AgentSession` per conversation; STT, LLM and TTS plugins (replaceable); the primary agent and specialist agents built from capability configs; thin tool handlers that call the gateway with the session credential; speech normalisation (amounts, dates, Hindi in Devanagari); forwarding session events and greeting frames | Hold DB credentials, connector secrets or MCP connections. Contain business rules or permission logic. Accept identity from LLM arguments. Persist raw audio. |
| **voiceid** | Enrolment quality checks, embedding generation (in memory), encrypted profile storage, 1:N candidate ranking, threshold bands, profile update and deletion | Create sessions or grant anything. Its only output is a ranked candidate list with scores. |
| **identity** | Tenants, sites and org units, employees, roles and role assignments, PIN credentials (Argon2id hashes), lockouts, devices, auth sessions, external identity links (TalkIMS employee ↔ ERP employee ID) | Know anything about business domains. |
| **conversation** | Transcript of record built from forwarded LiveKit session events (turns, handoffs, tool calls, metrics), and its retention | Run an agent loop (LiveKit does this). |
| **capabilities** | Per-domain specialist config: description, instructions, knowledge, tool names, entry permission; routing configuration (which transfers exist) | Contain execution code that bypasses the gateway. |
| **tools** | Tool registry (schema, effect, risk, required permission, confirmation rule, timeout, idempotency; source of the LiveKit tool schemas); **internal execution gateway API** (authenticated per worker and per session); PendingActions and confirmation evidence; issued references; the gateway pipeline: validate → inject identity → authorise → confirm → execute → shape → audit | Trust any identity or tenant value supplied by the LLM. |
| **policy** | Role→permission mapping per tenant, scope rules (self / team / site / all), field redaction, confirmation and step-up rules | Be bypassable. There is no "admin LLM" path. |
| **connectors** | Canonical domain ports (`InventoryPort`, `HRPort`, `AccountsPort`), adapters (mock-HTTP now; ERPNext, Odoo, Tally, MCP later), per-tenant connector bindings, error mapping to canonical error codes | Leak vendor-specific shapes to tools or prompts. |
| **audit** | Append-only record of authentication events, every tool invocation that changes state, denials, confirmations and profile lifecycle events | Be editable through the application. |
| **platform** | Config, service-to-service auth, secrets and KMS access, envelope encryption, OpenTelemetry, structured logging with redaction | Hold domain logic. |

**Cross-module rule:** modules talk only through each module's public service interface. This is enforced in CI with an import-boundary linter. Every business operation carries a **`RequestContext`**: tenant, employee, session, roles, site, locale and correlation ID. The context is built by `identity` and is never produced by an LLM.

---

## 3. Identity: enrolment and runtime authentication

### Principles

- **Voice identifies, PIN authenticates, backend authorises.** A voice match only pre-selects who the speaker probably is.
- **PINs are never spoken.** They are entered on an on-screen keypad and never pass through STT, the LLM or transcripts.
- **No accuracy claims.** Thresholds are calibrated on our own pilot data. We measure false-accept and false-reject rates ourselves.
- **No raw audio retained by default.** Embeddings are computed in memory, and audio buffers are discarded after processing.

### Enrolment flow

1. An admin creates the employee in TalkIMS (manual entry or CSV in the MVP; later synced from an HRMS) **[A]**. The employee gets a one-time enrolment code, or an admin runs a supervised enrolment on a device.
2. The employee authenticates with the enrolment code and **sets a PIN** (6 digits, hashed with Argon2id).
3. **Consent screen.** The employee sees what is stored (a mathematical voice representation, not a recording), its purpose (convenience identification only), retention, and how to delete it. Consent is recorded with a policy version and timestamp. Voice enrolment is **optional**: an employee who declines uses identity selection plus PIN.
4. **Sample capture.** The employee reads 3–5 short prompted phrases. Client and server check duration, clipping, noise level and single-speaker presence, and ask again if a sample fails.
5. The server generates speaker embeddings in memory and discards the audio. It stores the embeddings with **envelope encryption** (a per-tenant data key wrapped by a KMS key), tagged with **embedding model version** and capture metadata.
6. An audit event `voice_profile.enrolled` is written.

**Update:** re-enrol from an authenticated session, replacing the old embeddings. Also offered when match scores drift low over time.
**Deletion:** the employee (self-service) or an admin can delete. Embeddings are hard-deleted, and the audit record keeps only the fact of deletion. Offboarding an employee triggers deletion automatically.
**Model change:** profiles are tied to the embedding model version, so changing the model needs re-enrolment. See Risks.

### Runtime identification and authentication

```
Tap "Start" → speak a greeting ("Hi, it's Ravi") ─► voiceid: embedding → compare against
tenant's enrolled profiles (optionally scoped to device's site) → ranked candidates
        │
        ├─ Strong, unambiguous match ──► "Ravi Kumar?" pre-selected → PIN keypad
        ├─ Ambiguous (top candidates close) ──► show top 2–3 names → user taps → PIN
        └─ No match / not enrolled / poor audio ──► "I couldn't recognise you" →
                                                   search name or employee ID → PIN
PIN verified (identity) ─► auth session created; voice match score stored as a signal only
PIN failed ─► retry; lockout after N failures per employee and per device (persisted)
```

- The greeting doubles as an STT sample. It is not a secret passphrase (text-independent matching).
- Candidate names are shown only on **registered tenant devices or authenticated tenant URLs**, so the org directory is not exposed to the public internet.
- Threshold bands are **per-tenant config**. They start conservative and are tuned from pilot data **[D]**.

### Sessions and shared devices

- **Device registration:** a browser becomes a tenant device by redeeming an admin-issued code. The device is marked **shared** or **personal**.
- **Sessions:** a short-lived access token plus a refresh token, bound to the device and the employee. On shared devices: idle timeout of about 3 minutes and an absolute limit of about 30 minutes **[A]**, a visible "Signed in as Ravi" banner, a one-tap and spoken "sign out" or "switch user", and no remembered identity. On personal devices: longer sessions, but still a PIN at every new session.
- **Voice channel binding:**
  - After the PIN, the api issues a short-lived **LiveKit Cloud** room token (participant = session) and dispatches the TalkIMS agent with a **signed session reference**.
  - The worker exchanges the reference for a **session credential**, which it keeps in `userdata` and sends on every gateway call.
  - Signing out or a session timeout revokes the credential, and the worker ends the agent session. Before sign-in, a registered device can get a narrowly scoped token used only for the identification greeting.
- **Step-up:** high-risk actions require PIN re-entry no matter how old the session is.
- **Speaker-drift signal (phase 2):** compare per-turn embeddings against the session employee. A mismatch never grants anything. It can only *add* friction, such as requiring PIN re-entry before the next write.
- **Unidentified speaker:** no business data is spoken until a PIN-authenticated session exists. The assistant can still explain how to sign in.

---

## 4. Voice interaction flow (speech → action → spoken response)

*Revised in v0.3. LiveKit Agents runs the agent loop. TalkIMS runs the gateway.*

1. **Connect.** After the PIN, the api issues a LiveKit Cloud room token. It dispatches the TalkIMS agent with a **signed session reference** in the job metadata. The worker's entrypoint exchanges that reference with the internal API for two things:
   - a **session credential**, which is short-lived and scoped to this session;
   - a **context snapshot**: display name, role summary, locale, and entitled specialists.

   Both are stored in the `AgentSession`'s `userdata`. That object is server-side Python state, and the LLM never sees the credential.
2. **Capture.** Push-to-talk. `livekit-client` publishes the mic track to the room.
3. **Transcribe.** The `AgentSession`'s STT plugin (Sarvam or ElevenLabs) streams partial and final transcripts, and LiveKit's turn detector decides when the turn ends.
4. **Agent turn.** The **active agent** runs the LLM through a LiveKit LLM plugin, using its own instructions and permission-filtered function tools. The active agent is either the primary TalkIMS agent or a specialist (section 5). LiveKit runs the tool-call loop, including several tool calls in one step.
5. **Tool → gateway.** Each function tool is a thin TalkIMS handler that calls the **internal execution gateway** (section 6), sending the session credential from `userdata`. The gateway does the rest:
   - resolves identity from the server-side session;
   - authorises the call and validates the arguments;
   - handles confirmation and idempotency;
   - picks the connector for this tenant;
   - writes the audit record.

   It returns a canonical result.
6. **Confirm writes.** Section 6.3. No write runs until there is server-side confirmation evidence.
7. **Respond.** The LLM writes the reply. A TalkIMS text-normalisation hook in LiveKit's TTS stage formats amounts and dates and writes Hindi words in Devanagari. The TTS plugin then streams the audio. Tool handlers push result cards to the client as LiveKit data messages.
8. **Persist.** The worker forwards LiveKit conversation events to the api: user and agent turns, tool calls, handoffs, and per-stage metrics. These become TalkIMS turn records. Business actions do not depend on this step, because the gateway has already audited them itself.

**Latency target [A]:** first audio within about 2.5 s for single-read requests. This is a target, not a claim. It is measured per stage (STT final, LLM first token, tool, TTS first audio) with tracing and LiveKit agent metrics. The PoC (section 11) produces the first real numbers.

---

## 5. Specialist agents on LiveKit Agents

*Revised in v0.3. LiveKit Agents is the agent-execution framework. TalkIMS does not build its own agent runtime.*

### 5.1 Pattern options

| Pattern | Strengths | Weaknesses | Decision |
|---|---|---|---|
| **One primary agent with all specialist tools** | Simplest; no handoff step; lowest latency | One prompt and tool list grows with every domain; domain instructions and knowledge get mixed; harder to evaluate per domain | **Fallback.** Same handlers and configs, so switching is a config change |
| **Primary agent that hands off to specialist agents** (LiveKit `Agent` handoff from a function tool) | Each specialist has its own instructions, knowledge and small tool set. Built into LiveKit. Permissions decide which handoffs exist. Follow-ups stay with the specialist | A domain switch costs an extra LLM step. A request spanning several domains is handled one domain after another | **Chosen for the MVP** |
| **Specialist as a bounded sub-task that returns to the caller** (LiveKit task-style agent) | Clean for short structured flows, such as collecting leave dates | More moving parts; behaviour with realtime models not verified | Use later for bounded flows |

### 5.2 Chosen design: primary agent and specialist agents via LiveKit handoffs

- **One worker process and one `AgentSession` per conversation.** All agents are LiveKit `Agent` instances inside that session. There are no per-specialist deployments.
- **The primary TalkIMS agent** handles greetings, help, out-of-scope requests, and sign-out or switch-user. Its tools:
  - `transfer_to_inventory`, `transfer_to_hr` and `transfer_to_accounts`, but only for the specialists this employee is entitled to. The list is built at session start from the context snapshot.
  - Non-business session tools, such as `sign_out`, which call the api.
- **Specialist agents (Inventory, HR, Accounts)** each have their own instructions, knowledge and domain tools, filtered by permission at session start. The gateway re-checks permission on every call anyway. Each specialist also has:
  - `return_to_primary` for off-domain requests;
  - `transfer_to_<other>` when the employee is entitled to that specialist.

  On handoff the chat context carries over, so the employee never repeats themselves.
- **Specialists stay active.** Follow-ups ("and in Mumbai?") go straight to the active specialist with no routing step.
- **Requests that span domains** ("Is cement in stock, and what's my leave balance?") are handled one domain at a time. The first specialist answers its part, then hands off with the rest of the request. Running them in parallel is deferred.
- **One pending confirmation per conversation.** It is enforced by the gateway, not by the agents.
- **Specialists are declarative capability configs:** name, description, instructions, knowledge, tool names, entry permission. A small **agent factory** builds LiveKit `Agent` instances from these configs plus the session's permissions. This factory is the only agent-specific framework code TalkIMS writes.
- **No hardcoded intent taxonomy.** Routing is domain-level only, through transfer-tool descriptions. A **text-mode eval suite** runs the same agents (routing and tool-call expectations) in CI.
- **Entity resolution through tools, not memory.** The LLM never invents IDs. For example, "12 mm TMT bars" → `find_materials` → candidates, then a clarification question if there are several. The gateway rejects any write whose IDs were not issued to this conversation by an earlier tool result.

### 5.3 What moves to LiveKit, and what TalkIMS keeps

| LiveKit Agents provides (TalkIMS does **not** build) | TalkIMS owns |
|---|---|
| The LLM request loop and tool-call execution loop, including several calls in one step | Capability configs and the agent factory |
| Function-tool schemas exposed to the LLM | Tool handlers: thin wrappers that call the gateway |
| Agent handoffs and carrying chat context across them | Identity, sessions, tenant context (`identity`) |
| Conversation history within the session | The execution gateway: validation, authorisation, issued-reference checks |
| Turn detection, interruptions, STT/LLM/TTS plugin pipeline | Write confirmations, PendingAction persistence, idempotency |
| Session events and per-stage metrics | Business audit, connector selection, transcript persistence and retention |

**Boundaries in one line each:**
- **Primary agent:** which specialist to hand to.
- **Specialist agent:** which tools, which parameters, and how to explain the result.
- **Tool handler:** passes calls to the gateway. No business logic.
- **Gateway:** decides whether a call is allowed and safe, and executes it. Never interprets language.

---

## 6. Tool execution and permission enforcement

*Revised in v0.3. The gateway is unchanged in substance. What changed is how LiveKit tools reach it.*

### 6.1 How specialist tools reach the gateway

```
LLM ─► LiveKit function tool (TalkIMS handler, in the worker)
        │  arguments from the LLM + session credential from userdata (never from arguments)
        ▼
   Internal execution gateway (api process, authenticated)
        │  service auth (worker) + session auth (employee) → RequestContext resolved server-side
        ▼
   policy → PendingAction / idempotency → connector (per-tenant binding) → business system
        │
        └─► canonical result + audit ─► handler ─► tool output (or ToolError) + UI card
```

- **The worker holds no database credentials, connector secrets or MCP connections.** If its LLM were fully compromised, it could still only call registered tools as the signed-in employee, and every one of those calls would pass through the gateway.
- **The gateway authenticates twice on every call.** It checks the worker's **service credential** and the employee's **session credential**. It then rebuilds the `RequestContext` (tenant, employee, roles, sites) from the identity store. Expired or revoked sessions are rejected.
- **One source for tool schemas.** LiveKit function-tool schemas are generated from the gateway's tool registry, so what the LLM sees and what the gateway validates cannot drift apart.
- **No identity or tenant parameters** exist on any tool.
- **LiveKit's native MCP support is not used.** MCP tools are registered in the gateway as adapters and exposed to agents as ordinary function tools (section 6.4).

### 6.2 Gateway pipeline (trusted code, every call)

**Tool definition contents:** name, domain, description, strict input schema, output schema, `effect` (read / write), `risk` (low / high), required permission and scope resolver, confirmation rule (`none` / `verbal` / `step_up_pin`), confirmation summary template, timeout, idempotency behaviour, connector operation binding.

1. **Validate** arguments against the schema. Reject unknown fields. Check that every ID was issued to this conversation by an earlier tool result.
2. **Resolve identity** from the session credential: tenant, employee and site.
3. **Authorise.** `policy` checks the permission (e.g. `hr.leave.read`) and the **scope** (e.g. `self` means `employee_id` must equal the session employee). A denial returns `PERMISSION_DENIED` with a speakable reason and an audit entry.
4. **Confirm (writes).** See 6.3.
5. **Execute** through the connector bound for this tenant, with a timeout and an **idempotency key** derived from the PendingAction ID.
   - Reads may retry once.
   - Writes are never blindly retried.
   - If the outcome is uncertain, the reply is: "I couldn't confirm it went through. Reference X. Please check before retrying."
6. **Shape.** Apply field redaction by role, and truncate large lists with a "showing top N" note.
7. **Audit.** Record writes, denials, confirmations, cancellations and step-ups, each with actor, tenant, tool, parameters hash, outcome, external reference and correlation ID.

**Canonical result classes** (each specialist is told how to speak them; handlers map them to tool output or `ToolError`): `ok`, `not_found`, `ambiguous` (with candidates), `business_rule_violation`, `permission_denied`, `confirmation_required`, `step_up_required`, `unavailable` / `timeout`, `partial`.

**Permissions model (MVP):** tenant-configurable roles map to permission strings with scopes, for example:
`inventory.stock.read[site|all]`, `inventory.material_request.create[site]`, `hr.leave.read[self|team|all]`, `hr.leave.submit[self]`, `hr.employee.read_basic[all]`, `accounts.invoice.read[all]`, `accounts.payment.read[all]`.
Policies are plain backend code plus role tables.

### 6.3 Write confirmations stay under TalkIMS control

1. **Prepare.** A write tool (e.g. `create_material_request`) calls the gateway. After validation and authorisation, the gateway **persists a PendingAction**: canonical parameters, parameters hash, a server-rendered summary, an expiry of about 2 minutes, and an idempotency key. It returns `confirmation_required` with the summary.
2. **Speak and show the server's text.** The handler shows a Confirm/Cancel card. It also has the agent speak the **server-rendered summary verbatim** through the session's say function, rather than letting the LLM paraphrase it (⚠ to be checked in the PoC; if this doesn't work, the agent is instructed to read the summary verbatim). The tool's result to the LLM is "awaiting employee confirmation". The handler disallows interruptions only while the write itself executes.
3. **Confirmation evidence comes from the server, never from the LLM.** The LLM can call `confirm_pending_action(id)` or `cancel_pending_action(id)`, but the gateway executes only when **all** of these hold:
   - the PendingAction belongs to this session, has not expired, and its parameters hash is unchanged;
   - **and** there is evidence. That is either a **Confirm-button event**, which the client sends through LiveKit RPC to the worker and on to the gateway with the session credential, or the **employee's own latest transcript** after the prompt. That transcript is forwarded by the worker from STT, not written by the LLM, and a narrow classifier in the gateway must judge it affirmative. An ambiguous reply means not confirmed.
4. **Execute the stored parameters only**, using the idempotency key. A repeated confirm returns the original outcome and never creates a second document.
5. **Step-up.** For high-risk actions the gateway returns `step_up_required`. The client shows the PIN keypad, the api verifies the PIN, and the gateway then proceeds. The PIN never enters the room audio, STT or the LLM.
6. **Expiry, cancellation or a new unrelated request** discards the PendingAction. Each of these is audited.

### 6.4 Prompt injection and MCP

- **Prompt injection.** Tool results (e.g. an ERP item description) are data. Even if an injected instruction gets through, it can only reach tools the employee may use. Writes still need server-side confirmation evidence, and IDs must come from earlier tool results.
- **MCP.** MCP is **one connector adapter type** behind the gateway.
  - An external MCP server is registered per tenant, and its tools are imported into the registry as **allowlisted entries** with TalkIMS permission, risk and confirmation metadata. Agents see them only as ordinary function tools whose handlers call the gateway.
  - Neither the LLM nor the LiveKit worker connects to MCP servers, PostgreSQL or arbitrary external APIs.

---

## 7. Mock business systems and future ERP integration

**Integration chain (same pattern per domain):**
`Inventory specialist → inventory tools → InventoryPort (canonical model) → adapter bound for this tenant → Mock ERP now / ERPNext, Odoo, etc. later`

**Canonical domain model (owned by TalkIMS, vendor-neutral):** Material, UnitOfMeasure, Location (warehouse or site), StockLevel, MaterialRequest; Employee (HR view), LeaveType, LeaveBalance, LeaveRequest; Party (supplier or customer), Invoice, Payment. Adapters translate to and from vendor shapes and map vendor errors to the canonical result classes.

**Per-tenant connector binding:** for each tenant and domain, which adapter to use, its config and a secrets reference. Domains can bind to **different systems**, e.g. Inventory → ERPNext, Accounts → Tally. Adapters declare **supported operations**, and tools whose operations the bound adapter lacks are hidden from the specialist. This handles ERPs without, say, a material-request concept.

**Mock ERP service:**
- A separate process with **its own database schema** and its own HTTP API, modelled on how real ERPs behave (documents with statuses, ledgers rather than mutable counters). TalkIMS never reads its database.
- **Deterministic seed** for a fictional company (e.g. "Acme Infra Pvt Ltd" **[A]**): 3 sites and warehouses, ~60 employees with managers, ~300 materials with UoMs and stock ledger entries, leave policies and a holiday calendar, ~200 supplier invoices with partial and complete payments.
- **Real rules and state changes:** leave cannot exceed balance; overlapping requests are rejected; weekends and holidays are excluded from day counts; requests move Draft → Pending approval → Approved/Rejected. Material requests check the material, quantity > 0, valid UoM, and locations the requester belongs to, and get document numbers. Invoice status is *derived* from payments (Unpaid, Partially paid, Paid, Overdue).
- **Fault injection** (latency, 5xx, timeouts) through config, to exercise error handling. A **reset** command for demos and tests.

**Real ERP path:** the first real adapter (recommended: **ERPNext inventory**, which has a REST API) is the proof that the boundary works. **Tally** usually needs an on-premise bridge (its integration interfaces run on the customer's machine), so it will need a small local connector agent. This is flagged as a risk, not designed now. Procurable, like any other product, could only ever be one optional adapter.

---

## 8. Core data ownership and conceptual entities

**TalkIMS is not a system of record for business data.** It owns identity, conversation, policy and audit data. Business data lives in connected systems and is fetched per request, with no business-data cache in the MVP.

| Owner module | Entities |
|---|---|
| identity | Tenant, Site/OrgUnit, Employee (directory record), Role, RoleAssignment, PinCredential, Device, AuthSession, ExternalIdentityLink |
| voiceid | VoiceProfile (encrypted embeddings, model version, quality meta), ConsentRecord |
| conversation | Conversation, Turn (transcript text, active agent, handoffs, latency) |
| tools | ToolInvocation, PendingAction (with confirmation evidence and idempotency key), IssuedReference |
| tools / capabilities | ToolDefinition, SpecialistConfig (code and config, versioned in the repo, not user data) |
| policy | Permission catalogue (code), tenant RolePermission mappings |
| connectors | ConnectorBinding (secrets held by reference only) |
| audit | AuditEvent (append-only) |
| Mock ERP (external) | Materials, stock ledger, material requests, leave data, invoices, payments |

Every TalkIMS table carries `tenant_id`, and tenant filtering is enforced in the repository layer. PostgreSQL row-level security is added in phase 2 as defence in depth. **Retention [D]:** raw audio none; transcripts 90 days; audit 7 years; voice profiles until deletion or offboarding.

---

## 9. Voice and AI technology evaluation, and recommended stack

*Revised in v0.2 and v0.3. LiveKit Cloud and LiveKit Agents are decided. Sarvam is accepted. Azure AI services are excluded from the stack. Vendor facts were checked against official documentation on 2026-12-10. **✓** = verified in docs (cited). **⚠** = not documented or contradictory, so it must be tested in the PoC. Sources are listed in 9.8.*

### 9.1 Responsibilities: these technologies are not interchangeable

| Responsibility | Technology | Who owns it in TalkIMS |
|---|---|---|
| Realtime transport (browser ↔ agent audio over WebRTC) | **LiveKit Cloud** (decided, permanent) and `livekit-client` (later the Android SDK) | Vendor platform |
| Voice agent runtime **and agent execution**: STT/LLM/TTS pipeline, turn detection, interruptions, LLM and tool-call loop, function tools, handoffs, in-session conversation state | **LiveKit Agents** with a Python worker (decided) | Vendor framework running TalkIMS agents (section 5) |
| Speech-to-text | **Sarvam Saaras** or **ElevenLabs Scribe** (chosen in the PoC) | Vendor, through a LiveKit STT plugin |
| Text-to-speech | **Sarvam Bulbul** or **ElevenLabs** (chosen in the PoC) | Vendor, through a LiveKit TTS plugin |
| Native speech-to-speech | **Gemini Live** (Configuration B, evaluated only) | Vendor, through a LiveKit realtime-model plugin |
| Reasoning LLM | **Gemini** or **Claude** (chosen in the PoC) | Vendor, through a LiveKit LLM plugin |
| Specialist definitions, routing configuration, agent factory | none | **TalkIMS** (configures LiveKit Agents; Google ADK not used) |
| Identity, sessions, tenant context, permissions, tool validation, confirmations, PendingActions, idempotency, audit, connector selection | none | **TalkIMS only, never delegated** |

### 9.2 Integration rules that hold for every configuration

1. **LiveKit tools are thin.** Every business function tool is a TalkIMS handler that calls the internal execution gateway (section 6.1). Business logic, credentials and connectors are never placed in the worker.
2. **Identity comes from the server, never from LLM arguments.** The worker gets a session credential when the agent is dispatched and keeps it in `userdata`. The gateway resolves identity and permissions from that credential.
3. **Confirmations, PendingActions and idempotency live in the gateway** (section 6.3). No vendor confirmation feature is used for business writes.
4. **No direct access.** The LLM, the worker and vendor agent features (ElevenLabs agent tools, LiveKit's native MCP support) never reach PostgreSQL, external APIs or MCP servers directly.
5. **TalkIMS keeps the transcript of record.** The worker forwards session events, and vendor-side logging and retention are set to the minimum each vendor allows.
6. **Speech and LLM providers stay replaceable.** Each is a LiveKit plugin setting, and the TalkIMS agent and tool code doesn't change between configurations A, B and C.

### 9.3 Vendor findings

**LiveKit Agents**
- ✓ Python and Node.js. `livekit-agents` 1.9.1 is current; 2.0 is in beta [L1][L6]. Both pipeline styles are supported, STT→LLM→TTS and realtime models, and plugins from different vendors can be mixed [L1].
- ✓ The browser client `livekit-client` works on iOS Safari and Android Chrome. iOS needs `Room.startAudio()` called from a tap [L5].
- ✓ The multimodal turn detector supports 14 languages including Hindi, [L4].
- ✓ Function tools exist, with `ToolError` for failures, and `disallow_interruptions()` is recommended for tools that write data [L3]. There is **no built-in confirmation pattern**, so confirmations are implemented in the TalkIMS gateway (section 6.3).
- ✓ LiveKit Cloud: the free tier gives 1,000 agent-minutes; the Ship plan is $50/month with 5,000 minutes, then $0.01/minute; Scale plan from $500/month [L6].
- ⚠ Whether LiveKit Cloud has India regions or edges. Behaviour of iOS Safari when the browser is backgrounded.

**Sarvam AI**
- ✓ **Saaras v4** is the recommended STT model. `saaras:v3-realtime` is legacy and Saarika is no longer in Sarvam's docs [S1]. Realtime runs over WebSocket at 8 or 16 kHz, with partial results and VAD or manual endpointing [S2].
- ✓ **Languages:** 23, including `hi-IN` and `en-IN`. The `codemix` mode writes English words in Latin script and Hindi words in Devanagari, which suits Hinglish. A `translate` mode outputs English [S1].
- ✓ **Latency:** about 200–250 ms from end of speech to final transcript. This is guidance in a Sarvam guide, not an SLA [S3].
- ✓ **Bulbul v4-flash** is the recommended TTS model. It covers 11 Indian languages with 200+ voices and supports HTTP streaming and WebSocket streaming [S4][S5].
- ✓ **Script matters for TTS.** Hindi must be written in **Devanagari**; romanised Hindi "significantly reduces output quality" [S4]. The response composer must therefore output Hindi words in Devanagari.
- ✓ **No published TTS latency** (time to first audio).
- ✓ **LiveKit plugins** are official [S6]. Python has STT, TTS and LLM, plus a realtime STT class (`STTRealtime`). Node has STT and TTS only, with no realtime STT.
- ⚠ **LiveKit's plugin docs lag Sarvam's.** LiveKit's pages name `saaras:v3-realtime` and `bulbul:v3`, while Sarvam's own guide passes v4 models.
- ⚠ The realtime STT socket does not reconnect automatically.
- ✓ **LLMs:** `sarvam-105b` (128K context) and `sarvam-105b-conversations` (32K, tuned for voice) [S7]. The API is OpenAI-compatible, with `tools`, `tool_choice`, parallel tool calls and `json_schema` output [S7].
- ⚠ **Tool-calling reliability is unknown.** Sarvam's per-model feature table is blank, so we must test it ourselves.
- ✓ **Pricing:** STT ₹0.49/min on pay-as-you-go. TTS v4-flash is ₹20 per 10,000 characters [S8].
- ✓ **Privacy statements conflict** [S9]:
  - The Trust Center says data stays in India and that one customer's data is not used to train models for other customers. It also says Sarvam runs on **Azure Central India**.
  - Workspace retention defaults to **indefinite**. Zero days is available for model APIs.
  - The public privacy policy says API audio may be used for training unless you opt out, and that data may be transferred abroad.

  Data-handling terms (retention, training use, processing region) are part of the vendor evaluation. Sarvam is an accepted provider, and its underlying cloud infrastructure is not a decision factor.

**ElevenLabs**
- ✓ **Scribe v3 Live** (`scribe_v3_live`) is the current realtime STT model [E1]. It streams over WebSocket and has an India residency host [E2].
- ✓ **Code-switching:** with `multilang_mode`, Scribe follows switches mid-sentence and writes each language in its own script. `secondary_languages` can restrict detection to Hindi and English. The docs warn that short phrases are error-prone [E3].
- ✓ **Turn handling:** VAD commit and `turn_prediction` are available. `turn_prediction` isn't in the SDK enums yet [E4].
- ✓ **Hindi accuracy:** rated "High Accuracy" (word error rate above 5% and up to 10%) for Scribe v2. No figure is published for v3 [E1].
- ✓ **Latency:** about 150 ms median to committed transcript, model-only and excluding network [E1].
- ✓ **TTS:** Flash v2.5 and v4 Turbo have about 100 ms model latency and support Hindi. The WebSocket input-streaming endpoint does **not** support v3 or v4 [E1][E5].
- ✓ **ElevenAgents** can call our own OpenAI-compatible LLM endpoint. Tools can be client tools (untrusted), webhook tools, code tools (which run on ElevenLabs' servers), or MCP tools [E6].
- ✓ **Speech Engine** (May 2026) does STT, turn-taking and TTS, while our server is the "brain" over a WebSocket [E7]. It is an alternative runtime to LiveKit, not a plugin for it.
- ✓ **Eleven Realtime** (speech-to-speech) does **not** allow our own LLM [E8].
- ✓ **LiveKit plugins** exist for both STT and TTS, but their defaults are deprecated or batch models [E9]. LiveKit Inference stopped serving ElevenLabs on 2026-08-31, so we need our own ElevenLabs key.
- ✓ **Pricing:** realtime STT $0.22/hour; TTS (Flash and v4 Turbo) $0.04 per 1,000 characters [E10].
- ✓ **India data residency and zero-retention mode are Enterprise-only** [E10].
- ⚠ Whether the LiveKit plugin passes `scribe_v3_live`, `multilang_mode` and `turn_prediction` through to ElevenLabs.
- ⚠ Hinglish error rates, and how mixed Devanagari and Latin text is pronounced.

**Gemini Live API and Gemini models**
- ✓ **Current models:** `gemini-4-live` (current) and `gemini-3.8-live` (stable) [G1].
- ✓ **Languages:** `hi` and `en-IN` are supported. On these models the session language can be set, and native-audio models "switch between languages naturally" [G2]. Vertex lists an `en-IN` & `hi-IN` bundle [G6].
- ✓ **Transcripts:** input and output transcription are both available, with a custom vocabulary of up to 1,000 terms [G2].
- ✓ **Function calling** [G3][G2]:
  - The current models default to **non-blocking** calls. Our code must send the function response.
  - **Barge-in discards pending function calls.**
- ✓ **Sessions:** each connection lasts about 10 minutes. Sessions resume via handles, and context compression makes them effectively unlimited [G4].
- ✓ **Browser connections:** ephemeral tokens can lock the model, config and instructions on the server side, but only on the Gemini API `v1beta` [G5].
- ✓ **Vertex region:** `gemini-3.8-live` is available in **asia-south1 (Mumbai)**, but the listed ML *processing* location is US/EU only [G6].
- ✓ **Pricing:** audio input $3 and audio output $12 per 1M tokens [G7].
- ✓ **LiveKit plugin:** `google.realtime.RealtimeModel`, which works with Vertex. Its default model is outdated, so it must be set explicitly. Native-audio models **cannot** be paired with a separate TTS [L2].
- ✓ **Text models** [G1]:
  - `gemini-4-hydrogen` is described as fast and efficient for agentic workflows.
  - `gemini-3.8-flash` is the stable alternative.
  - Function calling plus structured output is supported on Gemini 3/4.
  - LiveKit's `google.LLM` plugin exists, with a Vertex limit of one tool type per request [L2].
- ⚠ **Must test:**
  - Hinglish quality.
  - Whether `gemini-4-live` is on Vertex at all.
  - Whether audio can be *processed* in India.
  - How long a call can stay pending.

### 9.4 The three configurations compared

- **A** = LiveKit Agents + Sarvam STT/TTS + Gemini or Claude reasoning.
- **B** = LiveKit Agents + Gemini Live.
- **C** = LiveKit Agents + ElevenLabs STT/TTS + Gemini or Claude reasoning.

All three use the same TalkIMS agents (section 5), tool handlers and gateway. Only the plugin configuration differs.

| | **A: LiveKit + Sarvam + LLM** | **B: LiveKit + Gemini Live** | **C: LiveKit + ElevenLabs + LLM** |
|---|---|---|---|
| **Architecture** | Cascaded STT → LLM → TTS inside a LiveKit `AgentSession`. Clean fit with sections 4–6. | Gemini Live `RealtimeModel` in the same `AgentSession`, with the same agents and function tools. One model does hearing, reasoning and speaking. | Same shape as A, with ElevenLabs as the speech layer. |
| **Language capabilities** | ✓ Indian-first: 23 languages for STT, and a `codemix` mode built for Hinglish [S1]. ✓ TTS covers 11 Indian languages, but needs Devanagari input [S4]. ⚠ Real Hinglish accuracy. | ✓ `hi` and `en-IN` supported, with natural language switching [G2]. ⚠ Hinglish quality, and Hindi voice quality. | ✓ `multilang_mode` handles code-switching [E3]. ✓ Hindi supported in STT and TTS [E1]. ⚠ Short-phrase accuracy and mixed-script pronunciation. |
| **Latency considerations** | STT final about 200–250 ms after speech ends, per Sarvam guidance [S3]. ⚠ TTS time-to-first-audio is unpublished. Plus LLM hops. Mitigated by specialist affinity and streaming. | Potentially lowest: one model and no STT/TTS handoffs. But every business answer needs a tool round-trip into our backend, where a specialist runs a text LLM. Async calls and barge-in discards complicate this [G3]. | About 150 ms STT and about 100 ms TTS, both model-only figures [E1], plus network and LLM hops. ⚠ Over LiveKit from Indian networks. |
| **Tool execution integration** | **Best.** Standard LiveKit function tools → TalkIMS gateway. | **Workable, weakest.** Same handlers → gateway, but tool calls are non-blocking by default, pending calls are discarded on barge-in, and ⚠ handoffs and verbatim confirmation speech are unverified with a realtime model [G3]. | **Best**, same as A. ElevenAgents tool types are not used. |
| **Browser compatibility** | Same for all three: the LiveKit JS client on iOS Safari and Android Chrome ✓ [L5]. | Same. | Same. |
| **Operational complexity** | Medium: LiveKit, Sarvam and the LLM vendor. Python worker (already decided) is required for Sarvam realtime STT [S6]. ⚠ LiveKit plugin model versions lag Sarvam's; no automatic reconnect on realtime STT. | Lower vendor count. Must manage session resumption and connection limits [G4]. Choosing between Vertex and AI Studio affects tokens and regions. | Medium: three vendors. Plugin defaults are deprecated models, and v3 Live features may need a custom STT node ⚠ [E9]. |
| **Cost considerations** | STT ₹0.49/min; TTS ₹20 per 10k characters [S8]; plus LLM tokens and LiveKit. INR billing. | Audio $3 in / $12 out per 1M tokens [G7], plus LiveKit. Specialist LLM calls are extra. | STT $0.22/hour; TTS $0.04 per 1k characters [E10]; plus LLM and LiveKit. India residency and zero-retention need an Enterprise contract. |
| **Vendor lock-in** (LiveKit is a deliberate, permanent choice in all three) | Low for speech and LLM: both are plugin swaps. | **High.** Voice and reasoning are coupled to one model family, and native audio can't swap TTS [L2]. | Low to medium. Plugin swap, but residency and zero retention depend on an Enterprise contract. |
| **Data residency / privacy** | India-only residency claimed. Retention defaults to indefinite (set to zero). Public policies conflict, so terms are confirmed in the PoC [S9]. | Mumbai availability, but processing is listed as US/EU only ⚠ [G6]. | India residency and zero retention are available on Enterprise [E10]. |
| **Suitability for TalkIMS** | **High. Leading candidate.** | **Medium-low for the MVP.** Time-boxed experiment. | **High. Direct challenger to A.** |

### 9.5 Google ADK: not used

**Decision (v0.3):** do not use Google ADK in the initial implementation.
- LiveKit Agents already provides what the MVP specialist design needs: function tools, the tool-call loop, agent handoffs and session conversation state. A second agent framework would duplicate it.
- TalkIMS also does **not** build a generic custom orchestrator. It owns only the application layer: capability configs, routing configuration through transfer tools, permissions, business policy, confirmations, persistence and audit.
- Earlier findings that support this are kept for the record [A1–A6]:
  - ADK's built-in confirmation does not support database-backed sessions.
  - Its live and LiveKit paths are experimental and centred on Gemini.
  - Its 2.x releases include breaking changes.

### 9.6 Recommendation for the first technical proof of concept

**Build the PoC on LiveKit Cloud and LiveKit Agents (Python worker), using the section 5 agent design.** Within that:
- **Run a speech bake-off: Configuration A (Sarvam) against Configuration C (ElevenLabs).** Swapping between them only changes plugin configuration.
- **Run Configuration B (Gemini Live) as a 2–3 day experiment** using the same agents and tool handlers.

PoC details:
- **Scope:**
  - voice on iOS Safari and Android Chrome;
  - PIN sign-in, then room token and session credential;
  - primary agent with handoff to Inventory and HR;
  - one confirmed write, with Confirm button and spoken confirmation;
  - the full gateway path against the mock ERP.
- **Speech candidates:**
  - **Sarvam:** Saaras v4 realtime in `codemix` mode; Bulbul v4-flash.
  - **ElevenLabs:** Scribe v3 Live with `multilang_mode`; Flash v2.5 or v4 Turbo.
- **Reasoning LLM candidates:** `gemini-4-hydrogen` and `claude-opus-5-5` (low effort), both through LiveKit LLM plugins. `sarvam-105b-conversations` is checked for tool-calling reliability only.
- **Test set:** about 150 scripted utterances recorded **with explicit consent for evaluation only**, in Hindi, Indian English and Hinglish. They cover material names, quantities, dates, rupee amounts and employee names. There is also a small live sample from Indian 4G networks.
- **Measurements:**
  - word error rate, and **entity accuracy** (the number that matters);
  - end-of-speech → first-audio latency, p50 and p90;
  - Hindi/Hinglish TTS naturalness, rated by a native-speaker panel;
  - handoff and tool-call accuracy on the eval suite, plus the latency each handoff adds;
  - barge-in behaviour;
  - cost per 3-minute conversation;
  - each vendor's data-handling terms (retention, training use, processing region).
- **Decision rule [D]:** pick the speech vendor with the better Hinglish entity accuracy, provided its p90 latency is within target. If they are tied, prefer Sarvam (Indian-language focus, INR pricing). Pick the LLM on handoff and tool accuracy first, latency second, cost third.

### 9.7 Recommended stack (updated)

| Concern | Recommendation | Reasoning |
|---|---|---|
| Backend | **Python 3.12, FastAPI**, **Pydantic v2**, asyncio | One language for the api, the LiveKit Agents worker (the Python SDK has the fullest plugin coverage, including Sarvam realtime STT [S6]), audio/ML and connectors. Pydantic models generate the tool schemas shared by the gateway and the LiveKit tools. |
| Realtime voice and agent execution | **LiveKit Cloud** + **LiveKit Agents (Python worker)** + `livekit-client` | Decided. WebRTC transport, turn detection with Hindi support, and multi-vendor pipelines. Function tools, handoffs and session state replace a custom agent runtime. |
| STT / TTS | **Sarvam (Saaras v4, Bulbul v4-flash)** or **ElevenLabs (Scribe v3 Live, Flash/v4 Turbo)**, chosen in the PoC **[D]** D12 | Both are verified for Hindi and code-mixed speech, and both plug into LiveKit. Sarvam is an accepted provider. |
| Pipeline style | **Cascaded STT → LLM → TTS** inside LiveKit Agents; Gemini Live evaluated as Configuration B | Auditable text at each step, server-controlled tools, swappable vendors. **[D]** D6. |
| Reasoning LLM | **Gemini (`gemini-4-hydrogen`)** or **Claude (`claude-opus-5-5`, low effort)**, through LiveKit LLM plugins, chosen in the PoC | Handoff and tool accuracy first, then latency, then cost. **[D]** D7. |
| Agent layer | LiveKit `Agent` classes built by a TalkIMS agent factory from capability configs; **no ADK, no custom generic runtime** | Native framework features. TalkIMS code is limited to configs, thin handlers and the gateway. |
| Execution gateway | Internal authenticated API in the api process (tools, policy, PendingActions, idempotency, audit, connectors) | The trusted boundary. The worker holds no data-layer credentials. |
| Data | **PostgreSQL 16**, SQLAlchemy 2, Alembic | One reliable store for everything TalkIMS owns. Redis only when we scale horizontally. |
| Voice embeddings | **ECAPA-TDNN speaker model** (e.g. SpeechBrain), run in-process on CPU behind a `VoiceEmbedder` port | Self-hosted model, so biometric data never leaves our infrastructure. Model licence to be confirmed **[D]**. |
| Crypto | Argon2id (PINs), AES-256-GCM envelope encryption, cloud KMS | Standard and boring, which is what we want. |
| Frontend | **TypeScript, React + Vite, PWA**, `livekit-client`, Tailwind | Mobile-first and installable. LiveKit handles mic capture, echo cancellation and WebRTC on iOS and Android browsers. An Android app later uses LiveKit's Android SDK and the same api. |
| Observability | OpenTelemetry traces (turn → STT → LLM → tool → gateway → connector → TTS) plus LiveKit agent metrics; logs with PII and PIN redaction | Latency budgets and incident analysis per stage. |
| Dev / deploy | Docker Compose locally (api, agent worker, mock-erp, postgres) connected to a LiveKit Cloud project; containers in one region; GitHub Actions CI | The agent worker connects outbound to LiveKit Cloud. The worker runs as a container next to the api (D11, decided). |

### 9.8 Sources (official documentation, retrieved 2026-12-10)

- **LiveKit:**
  - [L1] https://docs.livekit.io/agents/ and https://docs.livekit.io/agents/models/
  - [L2] https://docs.livekit.io/agents/models/realtime/plugins/gemini/ and https://docs.livekit.io/agents/models/llm/plugins/gemini/
  - [L3] https://docs.livekit.io/agents/logic/tools/definition/
  - [L4] https://docs.livekit.io/agents/build/turns/turn-detector/
  - [L5] https://docs.livekit.io/reference/client-sdk-js/
  - [L6] https://livekit.com/pricing and https://pypi.org/project/livekit-agents/
- **Sarvam:**
  - [S1] https://docs.sarvam.ai/api/api-guides-tutorials/models/saaras
  - [S2] https://docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/realtime-streaming.md
  - [S3] https://docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/use-cases/ivr-contact-center.md
  - [S4] https://docs.sarvam.ai/api/api-guides-tutorials/models/bulbul
  - [S5] https://docs.sarvam.ai/api/api-guides-tutorials/text-to-speech/streaming-api/web-socket.md
  - [S6] https://docs.livekit.io/agents/models/stt/plugins/sarvam/, https://docs.livekit.io/agents/models/tts/sarvam/ and https://docs.livekit.io/agents/models/llm/sarvam/
  - [S7] https://docs.sarvam.ai/api/token-factory/models/sarvam-105b and https://docs.sarvam.ai/api/token-factory/chat-completions
  - [S8] https://docs.sarvam.ai/api/getting-started/pricing
  - [S9] https://www.sarvam.ai/trust-center, https://docs.sarvam.ai/api/platform/data-retention and https://www.sarvam.ai/privacy-policy
- **ElevenLabs:**
  - [E1] https://elevenlabs.io/docs/overview/models
  - [E2] https://elevenlabs.io/docs/api-reference/speech-to-text/v-1-speech-to-text-realtime
  - [E3] https://elevenlabs.io/docs/eleven-api/guides/how-to/speech-to-text/realtime/language-options
  - [E4] https://elevenlabs.io/docs/eleven-api/guides/how-to/speech-to-text/realtime/transcripts-and-commit-strategies
  - [E5] https://elevenlabs.io/docs/developers/websockets
  - [E6] https://elevenlabs.io/docs/agents-platform/customization/llm/custom-llm and https://elevenlabs.io/docs/eleven-agents/customization/tools
  - [E7] https://elevenlabs.io/docs/overview/capabilities/speech-engine
  - [E8] https://elevenlabs.io/docs/overview/capabilities/eleven-realtime
  - [E9] https://docs.livekit.io/agents/models/stt/elevenlabs/ and https://docs.livekit.io/agents/models/tts/elevenlabs/
  - [E10] https://elevenlabs.io/pricing/api, https://elevenlabs.io/docs/overview/administration/data-residency and https://elevenlabs.io/docs/eleven-api/resources/zero-retention-mode
- **Google (Gemini):**
  - [G1] https://aistudio.google.com/docs/models
  - [G2] https://aistudio.google.com/docs/live-api/capabilities
  - [G3] https://aistudio.google.com/docs/live-api/tools
  - [G4] https://aistudio.google.com/docs/live-api/session-management
  - [G5] https://aistudio.google.com/docs/live-api/ephemeral-tokens
  - [G6] https://docs.cloud.google.com/gemini/platform/models/gemini/3-8-live and https://docs.cloud.google.com/vertex-ai/generative-ai/docs/live-api/configure-language-voice
  - [G7] https://aistudio.google.com/docs/pricing
- **Google (ADK):**
  - [A1] https://adk.dev/ and https://github.com/google/adk-python/releases
  - [A2] https://adk.dev/callbacks/types-of-callbacks/
  - [A3] https://adk.dev/tools-custom/confirmation/
  - [A4] https://adk.dev/agents/models/anthropic/
  - [A5] https://adk.dev/live/workflows/ and https://adk.dev/live/architectures/cascade/
  - [A6] https://adk.dev/integrations/livekit/

Notes on the sources:
- Two ElevenLabs pages returned HTTP 403 and were checked through official search snippets: realtime STT capabilities, and zero-retention mode.
- Gemini API docs now redirect from ai.google.dev to aistudio.google.com.

---

## 10. Suggested initial project structure

```
talkims/
  apps/
    web/                         # React PWA (livekit-client voice UI, PIN keypad, cards, admin-lite)
  backend/
    src/talkims/
      main.py                    # api process: app assembly; public API + internal gateway API
      agent_worker.py            # LiveKit Agents worker entrypoint (same codebase, separate process)
      platform/                  # config, db, crypto/kms, telemetry, service auth
      identity/                  # tenants, employees, roles, pin, devices, sessions,
                                 # LiveKit room tokens + agent dispatch, session credentials
      voiceid/                   # enrolment, embedder port+adapter, matcher, profiles, consent
      agents/                    # agent factory (capability config → LiveKit Agent), primary agent,
                                 # thin tool handlers → gateway client, STT/TTS/LLM plugin config,
                                 # speech normaliser hook, session-event forwarding
      conversation/              # transcript of record: turns, handoffs, tool-call log, retention
      capabilities/
        inventory/               # specialist config: instructions, knowledge, tool names, entry permission
        hr/
        accounts/
      tools/                     # registry (schema source), gateway pipeline, PendingActions,
                                 # confirmation evidence, idempotency, issued references
      policy/                    # permission catalogue, scope resolvers, redaction
      connectors/
        ports/                   # inventory.py, hr.py, accounts.py (canonical models)
        adapters/mock_http/      # adapter for the mock ERP
        adapters/erpnext/        # (post-MVP)
        adapters/mcp/            # (post-MVP) registered MCP tools behind the gateway
      audit/
      admin/                     # admin API: employees, roles, devices, enrolment, bindings
    tests/                       # unit + module-contract tests
    evals/                       # text-mode agent evals: expected handoffs and tool calls
    voice_evals/                 # PoC speech bake-off harness: consented test set, WER/entity/latency
  mock-erp/                      # separate service: own API, schema, rules, seed, fault injection
  docs/architecture/
  deploy/docker-compose.yml
```

---

## 11. Build sequence

*Revised in v0.3. The PoC comes first and proves the LiveKit Agents design end to end.*

### 11.1 Initial PoC sequence (about 3–4 weeks **[A]**)

| Step | Deliverable | Exit criterion |
|---|---|---|
| **P1. Skeleton and LiveKit Cloud** | Repo, CI, LiveKit Cloud project, minimal api, agent worker connecting to LiveKit Cloud, React PWA joining a room; primary agent answering by voice with one candidate STT/TTS/LLM | Two-way voice on iOS Safari and Android Chrome; per-stage latency visible |
| **P2. Mock ERP and gateway** | Mock ERP (inventory + HR subset, seed data, rules); internal gateway with registry, policy, issued-reference checks, audit; minimal identity (pick name + PIN → room token, dispatch, session credential) | Gateway rejects a call without a valid session; permission denial is audited |
| **P3. Specialists on LiveKit** | Agent factory; primary agent → Inventory and HR via handoffs; thin tool handlers; read tools end to end | Stock and leave-balance questions answered by voice; handoff and return work; eval suite runs in text mode |
| **P4. Confirmed writes** | PendingActions, Confirm card over RPC, confirmation from the transcript, server-rendered summary spoken, idempotency | Material request and leave request created exactly once; LLM-only "confirm" is refused; duplicate confirm returns the original result |
| **P5. Provider bake-off** | Configuration A against C on the consented test set; Gemini vs Claude; Configuration B experiment | Speech vendor and LLM chosen by the section 9.6 decision rule |
| **P6. PoC review** | Findings, latency numbers, open uncertainties (section 13) | Go/no-go on the agent pattern (handoffs vs single agent) and providers |

### 11.2 MVP phases after the PoC

| Phase | Deliverable | Exit criterion |
|---|---|---|
| **1. Harden the PoC path** | Full identity (devices, lockouts, shared-device rules), Accounts specialist, all mock ERP domains, all error classes, eval suite of about 100 scenarios | Routing and tool-selection evals pass at an agreed threshold **[D]** |
| **2. Voice polish** | Chosen STT/TTS plugins locked down, speech normaliser, barge-in tuning, reconnect handling, mobile UX | Real-device tests on mid-range Android Chrome and iOS Safari within the latency target |
| **3. Voice identification** | Enrolment with consent, matching bands, picker fallback, profile update and delete, offboarding deletion | Internal pilot calibration of thresholds; measured FAR/FRR reported, not assumed |
| **4. Hardening and pilot** | Rate limits, step-up PIN, admin-lite console (employees, roles, devices, audit viewer), redaction review, security review, vendor data terms finalised | Pilot with one team |
| **5. First real connector** (post-MVP) | ERPNext inventory adapter against the same port | Inventory evals pass unchanged against ERPNext |

Voice identification still comes after the PoC. Picking a name and entering a PIN already authenticates the employee fully.

---

## 12. Interaction examples

All three examples assume a PIN-authenticated session.

### Inventory: Ravi, site supervisor, Pune site

> **Ravi:** "Do we have 12 mm TMT bars at Pune? I need 200 for tomorrow."
> *Primary agent → `transfer_to_inventory` (handoff). Inventory agent → `find_materials("12 mm TMT bar")` → gateway → two matches.*
> **TalkIMS:** "I found two: 12 mm Fe500 and 12 mm Fe500D. Which one?"
> **Ravi:** "Fe500D."
> *Specialist → `get_stock(material=M-1042, all locations)` → Pune site 140, Chakan warehouse 620.*
> **TalkIMS:** "Pune site has 140 pieces of 12 mm Fe500D. Chakan warehouse has 620. Should I raise a material request to move 200 from Chakan to Pune, needed tomorrow?"
> **Ravi:** "Yes."
> *Specialist → `create_material_request(M-1042, 200, from=Chakan, to=Pune, required_by=2026-12-11)`. Gateway: `inventory.material_request.create` scope `site=Pune` ✓ → `CONFIRMATION_REQUIRED`, PendingAction created.*
> **TalkIMS** (server template): "Material request: 200 pieces, TMT bar 12 mm Fe500D, from Chakan warehouse to Pune site, needed by Friday 11 December. Shall I submit it?" *(card shows the same, with Confirm/Cancel)*
> **Ravi:** "Submit."
> *Gateway executes the stored parameters with an idempotency key → mock ERP validates and creates MR-2026-00412 (Pending approval) → audit event.*
> **TalkIMS:** "Done. Material request MR-2026-00412 is submitted and waiting for approval."

Ravi's first "yes" is not treated as confirmation. It answers the specialist's offer. Execution needs a yes to the server-rendered summary.

### HR: Meera, site engineer

> **Meera:** "How much casual leave do I have left?"
> *Primary agent → `transfer_to_hr`. HR agent → `get_leave_balance(type=casual)`. Gateway resolves `employee=Meera` from the session credential, scope `self` ✓.*
> **TalkIMS:** "You have 4 casual leave days left this year."
> **Meera:** "Apply for next Monday and Tuesday."
> *Specialist resolves the dates to 14–15 Dec 2026 → `submit_leave_request(casual, 2026-12-14, 2026-12-15)` → `CONFIRMATION_REQUIRED`.*
> **TalkIMS:** "Casual leave for 2 days, Monday 14 to Tuesday 15 December. It will go to Arjun for approval. Submit?"
> **Meera:** "Yes."
> *Mock ERP checks the balance, overlaps and the holiday calendar → LR-2026-0388 Pending approval.*
> **TalkIMS:** "Submitted. Leave request LR-2026-0388 is with Arjun. You'll have 2 casual days left once it's approved."
> **Meera:** "What's Arjun's leave balance?"
> *Gateway: `hr.leave.read` scope `self` only → `PERMISSION_DENIED`, audited.*
> **TalkIMS:** "I can't share other employees' leave details. I can give you Arjun's basic contact details if that helps."

### Accounts: Sanjay, accounts executive

> **Sanjay:** "What's the status of the Deccan Cement invoice from October?"
> *Primary agent → `transfer_to_accounts`. Accounts agent → `search_invoices(party="Deccan Cement", period=2026-10)` → one match INV-DC-2291.*
> *Two parallel reads: `get_invoice(INV-DC-2291)` and `get_payments(INV-DC-2291)`.*
> **TalkIMS:** "Invoice DC-2291 from Deccan Cement Supplies is for 4 lakh 82 thousand rupees. It's partially paid: 3 lakh was paid by NEFT on 20 November, and 1 lakh 82 thousand is outstanding. It was due on 30 November, so it's 10 days overdue."
> *Read-only, so no confirmation. The card shows the invoice and payment lines.*

Same question from **Ravi** (no `accounts.access`): the primary agent has no `transfer_to_accounts` tool, and the gateway would deny the tool anyway. TalkIMS replies: "Invoice information isn't available to your role. The accounts team can help with that."

---

## 13. Key risks, decisions and open uncertainties

### Risks

1. **Voice ID performance in real conditions.** Noise, short utterances, shared devices, colds, and 1:N matching that gets harder as headcount grows. *Mitigation:* voice ID is convenience only, PIN is always required, per-tenant calibration, site-scoped candidate sets, picker fallback.
2. **Biometric regulation.** Voice embeddings are likely biometric or sensitive personal data under laws such as India's DPDP Act, GDPR and Illinois' BIPA. *Mitigation:* explicit optional consent, no raw audio, encryption, deletion and offboarding. **Legal review required before the pilot.**
3. **LLM misrouting, wrong handoffs or wrong parameters.** *Mitigation:* tool-based entity resolution, issued-reference checks, server-rendered confirmations, text-mode eval suite in CI.
4. **The LLM claiming the employee confirmed.** *Mitigation:* the gateway requires server-side evidence (Confirm-button RPC, or the employee's own transcript judged affirmative). An LLM confirm call alone is never enough.
5. **Shared-device misuse** (someone walks away while signed in). *Mitigation:* short idle timeouts, step-up for high-risk writes, speaker-drift signal in phase 2.
6. **Latency.** A cascaded pipeline plus handoff steps adds delay. *Mitigation:*
   - specialists stay active for follow-ups;
   - fall back to a single agent if handoffs cost too much;
   - streaming TTS and LiveKit turn detection;
   - per-stage metrics.

   Gemini Live (Configuration B) remains the option if cascaded latency can't meet the target.
7. **Canonical model fit across real ERPs** (Tally and Odoo concepts differ). *Mitigation:* capability discovery per adapter; validate early with an ERPNext spike.
8. **Embedding model lock-in.** A model change forces re-enrolment. *Mitigation:* version tags; plan a re-enrolment campaign UX before changing models.
9. **Hinglish accuracy.** Both Sarvam (`codemix`) and ElevenLabs (`multilang_mode`) document code-mixing support, but accuracy is unproven. Tested in PoC step P5.
10. **Vendor data-handling terms.** Sarvam's privacy policy, Trust Center and retention default (indefinite) conflict. ElevenLabs India residency and zero-retention mode are Enterprise-only. Gemini Live's listed processing location is US/EU. *Mitigation:* treat data terms as an evaluation criterion. Set vendor retention to the minimum available from day one. Finalise the contractual terms for the chosen vendor before the pilot. Only consented test recordings are used before that.
11. **Fast-moving SDKs and plugins.** LiveKit plugin docs trail Sarvam and ElevenLabs model releases, and plugin defaults point to outdated models. *Mitigation:* pin explicit model IDs and SDK versions, write contract tests per plugin, and use a custom STT/TTS node if a plugin lags.
12. **Dependency on LiveKit Cloud and LiveKit Agents** (a deliberate, permanent choice). *Mitigation:* keep TalkIMS business logic outside the worker (gateway, policy, connectors), so the agent layer stays thin. Monitor LiveKit Cloud status and quotas as a production dependency.

### Decisions

| # | Decision | Status / recommendation |
|---|---|---|
| D1 | Languages at launch | Indian English **and Hinglish** from the first pilot if the PoC shows acceptable entity accuracy; otherwise English first. Full Hindi after the pilot |
| D2 | Hosting region and data residency | India region for TalkIMS services; all biometric data in-region; speech-vendor processing region assessed in the PoC |
| D3 | Employee master source of truth | TalkIMS directory in the MVP; HRMS sync later, with TalkIMS keeping identity-only fields |
| D4 | Retention periods | Audio none · transcripts 90 days · audit 7 years · voice profiles until deleted |
| D5 | Which actions need PIN step-up | Initially none of the demo writes; introduce for value thresholds and any future payment-initiating action |
| D6 | Cascaded vs speech-to-speech | Cascaded on LiveKit Agents (Configurations A/C). Gemini Live (Configuration B) evaluated in the PoC |
| D7 | Reasoning LLM | Decide in the PoC: `gemini-4-hydrogen` vs `claude-opus-5-5` (low effort) via LiveKit LLM plugins; handoff and tool accuracy first, then latency, then cost |
| D8 | Voice-ID threshold bands and site scoping | Conservative defaults, calibrated in the voice-ID pilot |
| D9 | Speaker-embedding model licence | Confirm commercial-use licence of chosen weights before the voice-ID phase |
| D10 | Multi-tenancy at launch | Multi-tenant-ready schema, single tenant in pilot |
| D11 | Where the LiveKit Agents worker runs | **Decided:** a container next to the api, connecting outbound to LiveKit Cloud. It has a private network path to the gateway and is easy to debug. It reaches the gateway only through the authenticated internal API |
| D12 | Speech vendor (STT/TTS) | **Sarvam (accepted provider) vs ElevenLabs**, decided by PoC measurements (section 9.6). Sarvam's underlying cloud infrastructure is not a decision factor |
| D13 | Agent framework | **Decided:** LiveKit Agents for agent execution, tool calling and handoffs. No Google ADK, no custom generic runtime |
| D14 | Specialist pattern | **Decided for the MVP:** primary agent plus specialist agents via LiveKit handoffs; single-agent fallback if handoff latency fails the target (section 5) |

### Remaining technical uncertainties (resolved in the PoC)

1. **Handoff behaviour.** How much latency a handoff adds. Whether chat context carries over cleanly when there are several handoffs. How handoffs behave with a realtime model (Configuration B).
2. **Speaking the server's confirmation text verbatim.** Whether the session's say function can be called reliably from inside a function tool without clashing with the LLM's own reply.
3. **Getting confirmation evidence to the gateway.** Whether the employee's latest final transcript is reliably available to the gateway before the LLM's `confirm_pending_action` call arrives. Also the RPC path for the Confirm button from `livekit-client` to the worker.
4. **Tool calls in flight during an interruption.** How LiveKit handles a tool call that is running when the employee interrupts. The gateway's idempotency must make this safe regardless.
5. **Plugin support for current models.** Whether the plugins accept the vendors' current models and options (Saaras v4 realtime, Bulbul v4-flash, Scribe v3 Live `multilang_mode`), or whether custom STT/TTS nodes are needed.
6. **Gemini Live as Configuration B.** Non-blocking tool calls, pending calls discarded on barge-in, whether the confirmation summary can be spoken verbatim, and processing region.
7. **LiveKit Cloud in India.** Region and edge latency from Indian mobile networks, iOS Safari background behaviour, and plan quotas for concurrent sessions.
8. **Text-mode evals.** Whether the agents can run in text-only mode for CI evals without a room, or need a thin test harness.

### Assumptions (consolidated)

- Pilot tenant with under 500 employees.
- Users speak Indian English and Hinglish.
- Indian business context (₹, ERPNext/Tally relevance).
- Employees use their own or shared Android/iOS phones with modern browsers.
- Network connectivity is available (no offline mode).
- Users are employees, not anonymous members of the public.
- Demo business data is fictional.
