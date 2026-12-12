"""Named AI colleagues: each agent's display name, and which words address it directly.

Agents keep their stable IDs (primary, inventory, hr: also their voice persona, see
agent_voices.py); names are only how employees talk to them. TALKIMS_COLLEAGUES (JSON,
e.g. {"hr": {"name": "Priya", "aliases": ["प्रिया"]}}) renames agents for a deployment;
the worker refuses to start if a name or alias would address two agents.

addressed() is deterministic, no LLM call: a name counts only when the employee speaks
*to* the agent ("Shruti, how many leaves…", "Hi Ravi …", "… what's left, Maya?"), not
when they mention it ("Ravi told me…", "रवि ने कहा…"). Unsure means None: routing then
stays as it is (the current agent, and the LLM's own handoff tools).
"""

from __future__ import annotations

import re
from functools import cache

# Aliases are the name as speech-to-text writes it (Sarvam codemix: Latin, Devanagari,
# and Odia script with an Odia STT language), plus common mishearings. Titles address
# the role ("HR, …"); being ordinary words, they need a comma or a greeting to count.
DEFAULTS: dict[str, dict] = {
    "primary": {
        "name": "Maya",
        "role": "the general assistant",
        "aliases": ["Maya", "Mayaa", "माया", "ମାୟା"],
        "titles": ["Assistant", "Main assistant", "TalkIMS", "असिस्टेंट"],
    },
    "inventory": {
        "name": "Ravi",
        "role": "the inventory specialist",
        "aliases": ["Ravi", "Ravee", "Robi", "रवि", "रवी", "ରବି"],
        "titles": ["Inventory", "Stock", "Inventory assistant", "इन्वेंटरी", "स्टॉक"],
    },
    "hr": {
        "name": "Shruti",
        "role": "the HR specialist",
        "aliases": ["Shruti", "Shruthi", "Sruti", "श्रुति", "श्रुती", "ଶ୍ରୁତି"],
        "titles": ["HR", "H R", "Human resources", "HR assistant", "एचआर", "एच आर"],
    },
}

# Words in front of a name that make it a greeting ("Hi Ravi"); fillers just skipped.
GREETINGS = {"hi", "hey", "hello", "helo", "namaste", "suno", "sunie", "suniye", "excuse",
             "me", "good", "morning", "afternoon", "evening", "arey", "arre", "oye", "हाय",
             "हेलो", "हैलो", "नमस्ते", "सुनो", "सुनिए", "अरे", "ନମସ୍କାର"}  # fmt: skip
FILLERS = {"ok", "okay", "so", "and", "um", "uh", "hmm", "achha", "acha", "accha", "haan",
           "han", "ji", "please", "ओके", "अच्छा", "हाँ", "हां", "तो", "जी"}  # fmt: skip
# A word after a name that makes it the subject or object of the sentence: a mention
# ("Ravi told me", "रवि ने कहा", "Ravi here", and the demo employee Ravi Kumar).
MENTIONS = {"told", "said", "says", "say", "asked", "asks", "is", "was", "has", "had",
            "will", "would", "and", "or", "s", "here", "this", "speaking", "kumar", "ne",
            "ko", "ka", "ki", "ke", "se", "bhi", "bol", "bola", "boli", "bole", "kaha", "ने",
            "को", "का", "की", "के", "से", "भी", "बोल", "बोला", "बोली", "कहा", "କହିଲେ",
            "କହିଥିଲେ"}  # fmt: skip
# Indian scripts' vowel signs and viramas are not \w, so their blocks are listed whole.
WORD = re.compile(r"[\w\u0900-\u0D7F]+|[,.!?;:\u0964|]")
PUNCT = set(",.!?;:\u0964|")


def words(text: str) -> list[str]:
    return [w.casefold() for w in WORD.findall(text)]


_config: dict[str, dict] = DEFAULTS


def colleagues() -> dict[str, dict]:
    return _config


def configure(overrides: dict[str, dict]) -> None:
    """Apply TALKIMS_COLLEAGUES. A new name drops the default name's aliases."""
    global _config
    out = {}
    for agent, default in DEFAULTS.items():
        given = overrides.get(agent, {})
        out[agent] = default | ({"aliases": []} if "name" in given else {}) | given
    check(out)
    _config = out
    _index.cache_clear()


def check(config: dict[str, dict]) -> None:
    """Refuse a name or alias that would address two agents."""
    owner: dict[tuple[str, ...], str] = {}
    for agent, c in config.items():
        for alias in [c["name"], *c.get("aliases", []), *c.get("titles", [])]:
            key = tuple(words(alias))
            if key in owner and owner[key] != agent:
                raise ValueError(f"'{alias}' would address both {owner[key]} and {agent}")
            owner[key] = agent


@cache
def _index() -> list[tuple[tuple[str, ...], str, bool]]:
    """(alias words, agent, is a title), longest first so "HR assistant" beats "HR"."""
    out = []
    for agent, c in colleagues().items():
        out += [(tuple(words(a)), agent, False) for a in [c["name"], *c.get("aliases", [])]]
        out += [(tuple(words(t)), agent, True) for t in c.get("titles", [])]
    return sorted(set(out), key=lambda x: -len(x[0]))


def _match(ws: list[str], i: int) -> tuple[str, bool, int] | None:
    """The alias starting at ws[i]: (agent, is a title, index after it, past a "ji")."""
    for alias, agent, title in _index():
        if tuple(ws[i : i + len(alias)]) == alias:
            end = i + len(alias)
            if end < len(ws) and ws[end] in ("ji", "जी"):
                end += 1
            return agent, title, end
    return None


def addressed(text: str) -> str | None:
    """The agent the employee speaks to by name or title, or None if they don't."""
    ws = words(text)
    found = set()
    # At the start, after any greeting or filler: "Hi Shruti", "Okay, Ravi, …".
    i, greeted = 0, False
    while i < len(ws) and (ws[i] in GREETINGS or ws[i] in FILLERS or ws[i] in PUNCT):
        greeted |= ws[i] in GREETINGS
        i += 1
    if (m := _match(ws, i)) is not None:
        agent, title, end = m
        after = ws[end] if end < len(ws) else None
        if greeted or after is None or after in PUNCT or (not title and after not in MENTIONS):
            found.add(agent)
    # At the end, after a comma: "… how many leaves do I have, Shruti?"
    tail = [w for w in ws if w not in PUNCT or w == ","]
    for n in range(1, 5):
        if len(tail) > n and tail[-n - 1] == "," and (m := _match(tail, len(tail) - n)):
            if m[2] == len(tail):
                found.add(m[0])
    return found.pop() if len(found) == 1 else None


def name(agent: str) -> str:
    return colleagues()[agent]["name"]


def introduction(agent: str) -> str:
    """For an agent's instructions: who it is, and who its colleagues are."""
    others = "; ".join(f"{c['name']} is {c['role']}" for a, c in colleagues().items() if a != agent)
    return (
        f"Your name is {name(agent)}; you are {colleagues()[agent]['role']} of TalkIMS. "
        f"Your colleagues: {others}. Employees may call you or them by name. If they "
        f"call a colleague by name, that colleague answers, not you."
    )
