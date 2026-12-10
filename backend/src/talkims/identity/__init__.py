"""identity: organisations (tenants), sites, employees, roles, PINs, devices, sessions.

Public interface for other modules (blueprint section 2: modules talk only through
each other's public service interface):

    RequestContext                     who is acting; satisfies policy.Subject
    resolve_worker_credential(db, c)   gateway: credential → RequestContext (or raises)
    issue_session_reference(...)       voice endpoint: reference for agent dispatch
    context_snapshot(ctx)              worker: non-secret identity summary
    SessionInvalidError                raised for missing/expired/revoked sessions
    install(app)                       mount the HTTP API (api process only)

Exports are resolved lazily: the agent worker imports `talkims.identity.room_tokens`
and must not load the database layer as a side effect.
"""

from importlib import import_module
from typing import Any

_EXPORTS = {
    "RequestContext": "talkims.identity.context",
    "SessionInvalidError": "talkims.identity.errors",
    "context_snapshot": "talkims.identity.worker_contract",
    "issue_session_reference": "talkims.identity.worker_contract",
    "resolve_worker_credential": "talkims.identity.worker_contract",
    "install": "talkims.identity.api",
}


def __getattr__(name: str) -> Any:
    if name in _EXPORTS:
        return getattr(import_module(_EXPORTS[name]), name)
    raise AttributeError(name)


__all__ = list(_EXPORTS)
