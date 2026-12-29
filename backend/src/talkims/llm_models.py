"""The language models an admin can choose from on the Setup page (used from the next call).

The hints are what the gold-set evaluation found (replayed server calls, Dec 2026).
"""

from __future__ import annotations

from typing import TypedDict


class Model(TypedDict):
    provider: str  # TALKIMS_LLM_PROVIDER's value
    name: str
    hint: str


MODELS: dict[str, Model] = {
    "gemma4": {
        "provider": "sarvam",
        "name": "Gemma 4 (Sarvam)",
        "hint": "Fast and low cost. The most reliable of the low-cost models tested.",
    },
    "sarvam-105b": {
        "provider": "sarvam",
        "name": "Sarvam 105B",
        "hint": "Fastest and cheapest, but mixes up items, dates and totals more often.",
    },
    "gemini-4-hydrogen": {
        "provider": "google",
        "name": "Gemini 4 Hydrogen (Google)",
        "hint": "Most accurate, but slower and costs the most. Needs Google AI credits.",
    },
}
DEFAULT = "gemma4"

# Who answers each turn (talkims.router) is decided by a small model from the same provider,
# so a call needs only one provider's credits. Anthropic calls use the Sarvam key they need
# for speech anyway.
ROUTERS = {"google": "gemini-3.5-flash-lite", "sarvam": "gemma4", "anthropic": "gemma4"}
