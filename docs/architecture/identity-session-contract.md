# Identity ↔ LiveKit worker session contract (v1)

Status: implemented on the api side; **not yet used** by the voice endpoint or the worker.
Implements blueprint v0.3, sections 3 ("Voice channel binding") and 4 (step 1).

## Goal

After an employee signs in with a PIN, the agent worker must act as that employee, with
three guarantees:

- the worker **never sees** the browser's access or refresh tokens, a PIN, or any database credential;
- the identity the worker acts for comes **only from the server**, never from the client, the LLM or tool arguments;
- signing out, switching user, a timeout, a PIN reset, deactivation or an admin revoke **stops the worker's credential at once**.

## Flow

```
Browser (signed in)            api (identity)                    LiveKit Cloud          worker
      │ POST /api/voice/session   │                                    │                     │
      │  Authorization: Bearer    │                                    │                     │
      │  + device cookie ────────►│ resolve session → RequestContext   │                     │
      │                           │ ref = issue_session_reference(     │                     │
      │                           │         ctx, room_name)            │                     │
      │                           │ room token, dispatch metadata      │                     │
      │                           │   {"session_kind": "employee_v1",  │                     │
      │◄──── room token ──────────│    "session_reference": ref}       │                     │
      │                           │   (signed into the token: the      │                     │
      │                           │    client cannot alter it)         │                     │
      │ join room ─────────────────────────────────────────────────────►│ dispatch job ──────►│
      │                           │◄── POST /internal/identity/session-references/exchange ─│
      │                           │      Authorization: Bearer <worker service token>       │
      │                           │      {session_reference, room_name}                     │
      │                           │─── {session_credential, context} ──────────────────────►│
      │                           │                                                  userdata│
      │                           │◄── gateway calls with session_credential (future) ──────│
```

## 1. Issuing a session reference (api, in-process)

```python
from talkims.identity import issue_session_reference
ref = issue_session_reference(db, identity_settings, ctx, room_name=room_name)
# ref.reference: "tks_…", single use, expires after TALKIMS_SESSION_REFERENCE_TTL_SECONDS (60 s)
```

- `ctx` must come from `resolve_access_token(...)` on the voice endpoint, i.e. a live session on the calling device.
- Only the SHA-256 digest is stored (`worker_session_grants.reference_digest`).
- `room_name` binds the reference to one room; the exchange must name the same room.

## 2. Exchange (worker → api)

`POST /internal/identity/session-references/exchange`

| | |
|---|---|
| Auth | `Authorization: Bearer <TALKIMS_WORKER_SERVICE_TOKEN>` (≥ 32 chars; endpoints answer 503 if unset) |
| Body | `{"session_reference": "tks_…", "room_name": "talkims-…"}` (unknown fields rejected) |
| 200 | `{"session_credential": "tkw_…", "context": <snapshot>}` |
| 401 | `detail.reason` ∈ `unknown_reference`, `reference_replayed`, `reference_revoked`, `reference_expired`, `room_mismatch`, `session_<end reason>`, `invalid_service_token` |

- **Single use.** A second exchange of the same reference is treated as a leak: it fails *and* revokes the credential issued by the first exchange.
- The worker keeps `session_credential` in `AgentSession.userdata` (server-side Python state). It must never appear in prompts, tool arguments, logs or room data messages.

### Context snapshot (`contract_version: 1`)

```json
{
  "contract_version": 1,
  "organisation": {"id": "…", "name": "Acme Infra Pvt Ltd"},
  "employee": {"id": "…", "code": "ACM-002", "display_name": "Ravi Kumar", "locale": "en-IN"},
  "home_site": {"id": "…", "code": "PUN", "name": "Pune Site"},
  "sites": [{"id": "…", "code": "PUN", "name": "Pune Site"}],
  "roles": [{"key": "site_supervisor", "name": "Site supervisor", "site": {"…": "…"}}],
  "permissions": ["hr.access[all]", "identity.pin.reset[site]", "inventory.access[all]", "…"],
  "entitled_specialists": ["inventory", "hr"],
  "session": {"id": "…", "device_kind": "shared", "expires_at": "…", "idle_timeout_seconds": 180}
}
```

A convenience copy for the greeting and for building the permission-filtered transfer
tools (blueprint section 5.2). It is **not** an authorisation source: the gateway
re-resolves the context from the store on every call.

## 3. Validating a credential

**In-process (the future execution gateway):**

```python
from talkims.identity import resolve_worker_credential, SessionInvalidError
ctx = resolve_worker_credential(db, credential, record_activity_now=True)
policy.enforce(db, ctx, "inventory.stock.read", Target(ctx.tenant_id, site_id=site))
```

**Over HTTP (the worker, e.g. at start and periodically):**

`POST /internal/identity/session-credentials/introspect` with the worker service token and
`{"session_credential": "tkw_…", "record_activity": false}` →
`{"active": true, "context": …}` or `{"active": false, "reason": "…"}` (always 200 for a
well-formed request, like OAuth token introspection).

A credential is active only while **all** hold: the grant is not revoked; its auth session
has not ended and is within its idle and absolute limits; the employee is active; the
device is not revoked; the organisation is active.

## Revocation and activity

- Ending the auth session (logout, switch user, idle/absolute expiry, PIN reset, deactivation, admin revoke, refresh-token replay) sets `revoked_at` on every worker grant of that session in the same transaction.
- Shared devices have a 3-minute idle timeout. Speaking to the agent makes no identity API call, so the worker must report activity: `record_activity: true` on introspection, or `record_activity_now=True` on gateway calls, on each user turn. Otherwise a voice-only conversation on a shared device is signed out after 3 minutes.

## What changes in the integration step (not done here)

1. `POST /api/voice/session`: require `active_auth` + device cookie, call `issue_session_reference`, put `{"session_kind": "employee_v1", "session_reference": …}` in the dispatch metadata, and use a participant identity derived from the session id instead of `anon-…`.
2. `room_tokens.accepted_session_kind`: accept `employee_v1`.
3. Worker entrypoint: exchange the reference before starting the `AgentSession`; refuse the job on failure; store credential and snapshot in `userdata`.
4. Worker: report activity per user turn, and end the agent session when introspection says `active: false` (poll, or a revocation push from the api via LiveKit room deletion; to be decided).
5. Web client: send the access token on `/api/voice/session`, and remove the "guest" notice.
