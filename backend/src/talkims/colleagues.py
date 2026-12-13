"""Named AI colleagues: who answers for each capability.

Capabilities (general, inventory, hr, maintenance) are what the router routes to and what the code
uses. A colleague is how employees meet a capability: a name, a role and what they
handle. Each capability also has its own voice (agent_voices.py, keyed by capability).

Names are set on the Setup page (saved with the organisation; the worker reads them at the
start of each call, use()). TALKIMS_COLLEAGUES (JSON) can also set them per deployment,
e.g. {"hr": {"name": "Priya"}}. Names are presentation only: routing never matches them.
"""

from __future__ import annotations

from talkims.platform.config import get_colleague_settings

CAPABILITIES = ("general", "inventory", "hr", "maintenance")

DEFAULTS: dict[str, dict[str, str]] = {
    "general": {
        "name": "Maya",
        "role": "the general assistant",
        "handles": "greetings, what the team can do, and anything no colleague handles yet",
    },
    "inventory": {
        "name": "Ravi",
        "role": "the inventory and production specialist",
        "handles": "stock of materials and products in the plant's stores, raising material "
        "requests, and the status of material requests (references like PO-0007); and "
        "production: what is to be made today, the status of production (build) orders "
        "(references like BO-0003), the raw material an order needs, and reporting the "
        "quantity produced, wastage and material used",
    },
    "hr": {
        "name": "Shruti",
        "role": "the HR specialist",
        "handles": "the employee's leave balance, applying for leave, and the status of "
        "leave requests, and the PIN the employee gives to confirm a leave application",
    },
    "maintenance": {
        "name": "Vikram",
        "role": "the maintenance specialist",
        "handles": "a machine that stopped, broke down, makes a noise or gives bad output "
        "(printing, lamination, die-cutting, pasting or cutting problems and defects), what "
        "to check and how to fix it from the plant's manuals and past breakdowns, and "
        "recording what fixed a problem",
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


_names: dict[str, str] = {}  # the Setup page's names, for the calls this process serves


def colleagues(names: dict[str, str] | None = None) -> dict[str, dict[str, str]]:
    """Everyone, with the Setup page's names (these, or the ones use() was given)."""
    names = _names if names is None else names
    env = get_colleague_settings().talkims_colleagues
    return configure({
        c: env.get(c, {}) | ({"name": names[c]} if names.get(c) else {})
        for c in set(env) | set(names)
    })  # fmt: skip


def use(names: dict[str, str]) -> None:
    """Use these names (from the api) from now on; refuses unknown, blank or shared ones."""
    global _names
    colleagues(names)
    _names = dict(names)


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
