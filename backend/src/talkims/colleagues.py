"""Named AI colleagues: who answers for each capability.

Capabilities (general, inventory, hr) are what the router routes to and what the code
uses. A colleague is how employees meet a capability: a name, a role and what they
handle. Each capability also has its own voice (agent_voices.py, keyed by capability).

TALKIMS_COLLEAGUES (JSON) renames colleagues per deployment, e.g.
{"hr": {"name": "Priya"}}. Names are presentation only: routing never matches them.
"""

from __future__ import annotations

from functools import cache

from talkims.platform.config import get_colleague_settings

CAPABILITIES = ("general", "inventory", "hr")

DEFAULTS: dict[str, dict[str, str]] = {
    "general": {
        "name": "Maya",
        "role": "the general assistant",
        "handles": "greetings, what the team can do, and anything no colleague handles yet",
    },
    "inventory": {
        "name": "Ravi",
        "role": "the inventory specialist",
        "handles": "stock of materials and products in the plant's stores, raising material "
        "requests, and the status of material requests (references like PO-0007)",
    },
    "hr": {
        "name": "Shruti",
        "role": "the HR specialist",
        "handles": "the employee's leave balance, applying for leave, and the status of "
        "leave requests, and the PIN the employee gives to confirm a leave application",
    },
}


def configure(overrides: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    """The defaults with a deployment's overrides; refuses unknown capabilities, blank or
    shared names."""
    unknown = set(overrides) - set(CAPABILITIES)
    if unknown:
        raise ValueError(f"TALKIMS_COLLEAGUES: unknown capability {sorted(unknown)}")
    out = {c: DEFAULTS[c] | {k: v.strip() for k, v in overrides.get(c, {}).items()}
           for c in CAPABILITIES}  # fmt: skip
    names = [out[c]["name"].casefold() for c in CAPABILITIES]
    if not all(names) or len(set(names)) != len(names):
        raise ValueError("TALKIMS_COLLEAGUES: every colleague needs its own name")
    return out


@cache
def colleagues() -> dict[str, dict[str, str]]:
    return configure(get_colleague_settings().talkims_colleagues)


def name(capability: str) -> str:
    return colleagues()[capability]["name"]


def team() -> str:
    """One line per colleague, for instructions and the router."""
    return "\n".join(
        f"- {c['name']}, {c['role']} ({cap}): {c['handles']}." for cap, c in colleagues().items()
    )


def introduction(capability: str) -> str:
    """For a colleague's instructions: who they are, and who the rest of the team is."""
    me = colleagues()[capability]
    return (
        f"You are {me['name']}, {me['role']} of TalkIMS. Introduce yourself by name when "
        f"you first speak to the employee in this call, briefly.\n"
        f"The team, each answering for their own area:\n{team()}\n"
        "The employee is passed to the right colleague automatically, before you reply: "
        "you never transfer anyone. If the employee mentions or asks about a colleague, "
        "talk about them naturally by name. If you are asked about something outside your "
        "area, say in one sentence which colleague handles it."
    )
