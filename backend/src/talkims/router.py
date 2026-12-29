"""The router: which colleague answers the employee's latest turn.

One small LLM request per turn (Gemini, or a model Sarvam hosts) returns a structured
decision (Decision). It reads the conversation; it never runs tools, never sees identity
and never authorises anything.
Application code then validates it and acts on it (policy()): stay with the colleague
who is talking, hand the turn to another one, or let the general colleague clarify or
say what isn't available. A failed, slow or invalid decision means: stay.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from functools import cache
from typing import Literal

from google import genai
from google.genai import types
from openai import AsyncOpenAI
from pydantic import BaseModel, ValidationError, model_validator

from talkims import colleagues

logger = logging.getLogger("talkims.router")

# Intents are the workflows each colleague actually has (their tools), plus what any
# turn can be. Anything else is rejected.
INTENTS: dict[str, tuple[str, ...]] = {
    "inventory": ("check_stock", "raise_material_request", "check_request_status",
                  "check_production_orders", "report_production", "inventory_question"),
    "hr": ("check_leave_balance", "apply_for_leave", "check_leave_status", "leave_question"),
    "general": ("help", "general_question"),
    "unknown": (),
}  # fmt: skip
ANY_INTENT = ("talk_to_colleague", "greeting", "acknowledgement", "goodbye", "ambiguous",
              "unsupported")  # fmt: skip
DECISIONS = ("continue", "switch", "clarify", "unsupported")
MIN_CONFIDENCE = 0.6  # a switch below this is not trusted: the general colleague clarifies
HISTORY_LINES = 6  # earlier lines of the conversation the router sees


def _variant(capability: str) -> dict:
    """One capability with only its own intents: the schema itself rules out mismatches."""
    return {
        "type": "object",
        "properties": {
            "decision": {"type": "string", "enum": list(DECISIONS)},
            "capability": {"type": "string", "enum": [capability]},
            "intent": {"type": "string", "enum": [*INTENTS[capability], *ANY_INTENT]},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "reason": {"type": "string"},
        },
        "required": ["decision", "capability", "intent", "confidence", "reason"],
    }


SCHEMA = {"anyOf": [_variant(c) for c in INTENTS]}


class Decision(BaseModel):
    decision: Literal["continue", "switch", "clarify", "unsupported"]
    capability: Literal["general", "inventory", "hr", "unknown"]
    intent: str
    confidence: float
    reason: str = ""

    @model_validator(mode="after")
    def _intent_fits(self) -> Decision:
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be between 0 and 1")
        allowed = INTENTS.get(self.capability, ()) + ANY_INTENT
        if self.intent not in allowed:
            raise ValueError(f"intent {self.intent!r} is not one of {self.capability}'s")
        return self


@dataclass
class Task:
    """What the colleague in charge is doing, for the router. Tracked from the
    conversation (talkims.agents.primary), not a workflow engine of its own."""

    capability: str = "general"
    intent: str | None = None
    # idle: nothing asked yet; in_progress: being handled; awaiting_reply: the colleague
    # asked the employee something (missing details, or to confirm); completed: answered
    # or done (a tool gave the answer, or a request was created).
    state: Literal["idle", "in_progress", "awaiting_reply", "completed"] = "idle"


@dataclass
class Route:
    """A decision and what it took (for logs, the latency panel and the benchmark)."""

    decision: Decision | None
    seconds: float
    error: str | None = None
    raw: str = ""
    usage: dict = field(default_factory=dict)


INSTRUCTIONS = """\
You route an employee's spoken requests inside TalkIMS, a voice assistant staffed by a \
team of AI colleagues. You never answer the employee. You decide who should answer their \
latest message, and return only the JSON decision.

The team:
{team}

How to decide:
- Judge what the employee wants now, using the conversation so far. The text comes from \
speech-to-text in English, Hindi, Hinglish or other Indian languages and may contain \
misheard words; judge the meaning, not the spelling.
- continue: the colleague already talking should answer. Use this for follow-ups, \
corrections, details they asked for, confirmations ("yes", "haan, submit karo"), \
acknowledgements, thanks and goodbyes, and anything that colleague can handle. When the \
task state is awaiting_reply, a short answer is almost always a reply to that colleague.
- switch: another colleague's area is clearly what the employee wants now, or the \
employee asks to talk to that colleague or department, by name or by role. Set \
capability to that colleague's capability.
- A name in the message is not a request to talk to that colleague. People also mention \
colleagues and employees who share their names; route by what is being asked. If the \
employee speaks to one colleague by name but asks about another colleague's area, route \
to the area.
- clarify: you cannot tell what they want, or which area it belongs to, even with the \
conversation so far. Set capability to general.
- unsupported: they want something no colleague handles (for example payroll, salary, \
invoices, travel, IT). Set capability to general.
- Questions about what the team can do, or what else they can get help with, belong to \
the general colleague. So does asking how to use TalkIMS, how to speak to it, or to be \
taught or shown ("kaise bolun", "sikhao"): intent help.
- intent: the closest of the listed intents for the colleague you choose; \
talk_to_colleague when they only ask for a colleague or department, ambiguous with \
clarify, unsupported with unsupported, acknowledgement for "ok", "hmm", thanks.
- confidence: from 0 to 1, how sure you are of the decision.
- reason: a few words."""


def _prompt(text: str, active: str, task: Task, history: list[tuple[str, str]]) -> str:
    c = colleagues.colleagues()
    lines = [f"{'Employee' if role == 'user' else c.get(role, {}).get('name', role)}: {said}"
             for role, said in history[-HISTORY_LINES:]]  # fmt: skip
    return (
        f"Colleague talking now: {c[active]['name']} ({active}).\n"
        f"Task: intent={task.intent or 'none'}, state={task.state}.\n"
        "Conversation so far (oldest first):\n"
        + ("\n".join(lines) or "(nothing yet)")
        + f"\n\nEmployee's latest message: {text}"
    )


@cache
def _client(api_key: str) -> genai.Client:
    return genai.Client(api_key=api_key)


def _config(model: str) -> types.GenerateContentConfig:
    # No thinking: the decision is small, and thinking is the slow part.
    thinking = (
        types.ThinkingConfig(thinking_budget=0)
        if model.startswith("gemini-2")
        else types.ThinkingConfig(thinking_level="minimal")
        if model.startswith("gemini-3")
        else None
    )
    return types.GenerateContentConfig(
        system_instruction=INSTRUCTIONS.format(team=colleagues.team()),
        response_mime_type="application/json",
        response_json_schema=SCHEMA,
        temperature=0.0,
        max_output_tokens=200,
        thinking_config=thinking,
    )


@cache
def _sarvam(api_key: str) -> AsyncOpenAI:
    return AsyncOpenAI(api_key=api_key, base_url="https://api.sarvam.ai/v2", max_retries=0)


async def _ask(model: str, api_key: str, prompt: str) -> tuple[str, dict]:
    """The model's raw answer and its token counts."""
    if model.startswith("gemini"):
        response = await _client(api_key).aio.models.generate_content(
            model=model, contents=prompt, config=_config(model)
        )
        g = response.usage_metadata
        usage = {"input": g.prompt_token_count, "output": g.candidates_token_count} if g else {}
        return response.text or "", usage
    answer = await _sarvam(api_key).chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": INSTRUCTIONS.format(team=colleagues.team())},
            {"role": "user", "content": prompt},
        ],
        response_format={
            "type": "json_schema",
            "json_schema": {"name": "decision", "strict": True, "schema": SCHEMA},
        },
        temperature=0.0,
        max_tokens=200,
        reasoning_effort="none",  # the decision is small, and reasoning is the slow part
    )
    u = answer.usage
    usage = {"input": u.prompt_tokens, "output": u.completion_tokens} if u else {}
    return answer.choices[0].message.content or "", usage


async def route(
    text: str,
    active: str,
    task: Task,
    history: list[tuple[str, str]],
    *,
    api_key: str,
    model: str,
    timeout: float = 1.5,
) -> Route:
    """The router's decision for the latest message. Never raises: errors are returned.
    history: (role, text), role "user" or a capability (the colleague who said it)."""
    started = time.perf_counter()
    raw = ""
    try:
        async with asyncio.timeout(timeout):
            raw, usage = await _ask(model, api_key, _prompt(text, active, task, history))
        decision = Decision.model_validate(json.loads(raw))
        return Route(decision, time.perf_counter() - started, raw=raw, usage=usage)
    except TimeoutError:
        error = f"timeout after {timeout} s"
    except (ValidationError, ValueError) as e:
        error = f"invalid: {e}".splitlines()[0]
    except Exception as e:  # noqa: BLE001 - a router failure must never end the call
        error = f"{type(e).__name__}: {e}"[:200]
    logger.warning("router: %s", error)
    return Route(None, time.perf_counter() - started, error=error, raw=raw)


async def warm(api_key: str, model: str) -> None:
    """A throwaway request when the call starts, so the first routed turn finds the
    connection to the provider already open (about 0.3-0.5 s less). Never raises."""
    await route("Hello", "general", Task(), [], api_key=api_key, model=model, timeout=5)


@dataclass
class Action:
    """What the application does with a decision."""

    capability: str  # who answers this turn
    note: str = ""  # extra instruction for that colleague's reply ("" = none)


CLARIFY = (
    "Routing: it isn't clear what the employee needs. Ask one short question to find out, "
    "mentioning what the team can help with if useful. Do not guess."
)
UNSUPPORTED = (
    "Routing: the employee asked for something no colleague handles yet. Say so honestly "
    "in one sentence, never invent an answer, and say briefly what the team can help with."
)


def policy(r: Route, active: str) -> Action:
    """Deterministic: what a decision (or its absence) means, given who is talking now."""
    d = r.decision
    if d is None:
        return Action(active)  # no decision (failed, slow or invalid): stay
    if d.decision == "unsupported" or d.intent == "unsupported":
        return Action("general", UNSUPPORTED)
    if d.decision == "clarify" or d.intent == "ambiguous" or d.capability == "unknown":
        return Action("general", CLARIFY)
    if d.decision == "continue":
        return Action(active)
    if d.confidence < MIN_CONFIDENCE:
        return Action("general", CLARIFY)  # an unsure switch: ask rather than guess
    return Action(d.capability)  # a switch (to the colleague talking now: simply stays)
