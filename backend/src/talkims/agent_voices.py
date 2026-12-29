"""Which Sarvam voice each agent speaks in: its default, or a person picked on the Talk page.

bulbul:v4-flash speaker names are person_language_style (e.g. aparna_hi_customer), so
a picked person is one voice per language: theirs in the reply's language if they have
one, else their English one (Sarvam reads any language with any voice).
"""

from __future__ import annotations

from functools import cache

from livekit.plugins.sarvam.models import BULBUL_V4_FLASH_SPEAKERS

# Each colleague's voice (by capability, see colleagues.py) per reply language; any other
# language uses the English one.
DEFAULTS = {
    "general": {"en-IN": "aparna_en_companion", "hi-IN": "aparna_hi_customer"},
    "inventory": {"en-IN": "shubh_en_numbers", "hi-IN": "shubh_hi_customer"},
    # Suchitra has no English voice; her Hindi one reads English too.
    "hr": {"en-IN": "suchitra_hi_ecomm", "hi-IN": "suchitra_hi_ecomm"},
    "maintenance": {"en-IN": "sunny_en_social", "hi-IN": "sunny_enhi_customer"},
}
# When a person has several voices in a language, the first of these styles wins.
STYLES = ("conversation", "conversational", "companion", "assistant", "customer")


@cache
def people() -> dict[str, list[str]]:
    """Every person with a voice, and the languages they have one in (en, hi, enhi, ...)."""
    out: dict[str, list[str]] = {}
    for speaker in BULBUL_V4_FLASH_SPEAKERS:
        person, language = speaker.split("_")[:2]
        if language not in out.setdefault(person, []):
            out[person].append(language)
    return dict(sorted(out.items()))


def valid(picks: object) -> dict[str, str]:
    """Only known agents and people from a picker's {agent: person}; the rest is dropped."""
    if not isinstance(picks, dict):
        return {}
    return {a: p for a, p in picks.items() if a in DEFAULTS and p in people()}


def default_person(agent: str) -> str:
    return DEFAULTS[agent]["en-IN"].split("_")[0]


def speaker(agent: str, language: str, person: str | None = None) -> str:
    """The speaker ID for this agent's reply in this language (e.g. hi-IN)."""
    if not person or person == default_person(agent) or person not in people():
        return DEFAULTS[agent].get(language, DEFAULTS[agent]["en-IN"])
    # their voice in this language, else their English one, else their first language's
    for code in (language.split("-")[0], "en", people()[person][0]):
        voices = [s for s in BULBUL_V4_FLASH_SPEAKERS if s.startswith(f"{person}_{code}_")]
        if voices:
            styled = [s for style in STYLES for s in voices if s.endswith(f"_{style}")]
            return (styled or voices)[0]
    raise AssertionError(person)  # unreachable: every person has a voice
