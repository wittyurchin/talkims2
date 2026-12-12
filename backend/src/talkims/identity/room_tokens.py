"""LiveKit room access tokens with server-controlled agent dispatch.

P1 sessions are anonymous: no employee identity exists until PIN authentication (P2).
The token says so explicitly (identity prefix and attribute) so nothing downstream can
mistake a P1 browser for an authenticated employee.
"""

from __future__ import annotations

import json
import secrets
from dataclasses import dataclass
from datetime import timedelta

from livekit import api

from talkims.platform.config import ApiSettings

SESSION_KIND_ANONYMOUS = "anonymous_p1"


@dataclass(frozen=True)
class RoomGrant:
    server_url: str
    room_name: str
    participant_identity: str
    participant_token: str
    expires_in_seconds: int


def issue_anonymous_room_grant(
    settings: ApiSettings, agent_voices: dict[str, str] | None = None
) -> RoomGrant:
    """Create a fresh room and a short-lived token that can only join that room.

    The agent dispatch is embedded in the signed token's room configuration, so the
    client cannot choose, add or alter which agent joins. The room is created (and the
    agent dispatched) when this participant first connects.
    """
    room_name = f"talkims-{secrets.token_urlsafe(12)}"
    identity = f"anon-{secrets.token_urlsafe(9)}"
    ttl = timedelta(seconds=settings.talkims_room_token_ttl_seconds)

    # agent_voices: the Talk page's voice picks (already checked), so the agent greets in them.
    meta: dict = {"session_kind": SESSION_KIND_ANONYMOUS}
    if agent_voices:
        meta["agent_voices"] = agent_voices
    dispatch_metadata = json.dumps(meta)

    token = (
        api.AccessToken(
            settings.livekit_api_key.get_secret_value(),
            settings.livekit_api_secret.get_secret_value(),
        )
        .with_identity(identity)
        .with_name("Guest (not signed in)")
        .with_ttl(ttl)
        .with_attributes({"talkims.auth": "anonymous"})
        .with_grants(
            api.VideoGrants(
                room_join=True,
                room=room_name,
                can_publish=True,
                can_publish_sources=["microphone"],
                can_subscribe=True,
                can_publish_data=True,  # needed for RPC (stop/interrupt control)
                can_update_own_metadata=False,
                room_create=False,
                room_admin=False,
                room_list=False,
                room_record=False,
            )
        )
        .with_room_config(
            api.RoomConfiguration(
                agents=[
                    api.RoomAgentDispatch(
                        agent_name=settings.talkims_agent_name,
                        metadata=dispatch_metadata,
                    )
                ],
                # Close abandoned rooms quickly so an idle agent does not keep running.
                empty_timeout=60,
                departure_timeout=20,
                max_participants=2,
            )
        )
        .to_jwt()
    )

    return RoomGrant(
        server_url=settings.livekit_url,
        room_name=room_name,
        participant_identity=identity,
        participant_token=token,
        expires_in_seconds=settings.talkims_room_token_ttl_seconds,
    )


SESSION_KIND_SIMULATION = "livekit_simulation"


def accepted_session_kind(job_metadata: str | None, *, is_simulation: bool) -> str | None:
    """Which agent jobs the worker serves; None means reject.

    - anonymous_p1: dispatched through a room token issued by our API.
    - livekit_simulation: a LiveKit Agent Simulation run. LiveKit Cloud marks these with a
      server-side dispatch attribute (only someone holding this project's credentials can
      start one) and sends no job metadata. They get the same anonymous agent.
    """
    if is_simulation:
        return SESSION_KIND_SIMULATION
    try:
        meta = json.loads(job_metadata or "{}")
    except json.JSONDecodeError:
        return None
    if isinstance(meta, dict) and meta.get("session_kind") == SESSION_KIND_ANONYMOUS:
        return SESSION_KIND_ANONYMOUS
    return None
