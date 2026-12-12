# ruff: noqa: E501
"""Routing benchmark: deterministic names (A), Sarvam Prism (B), the agents' own LLM (C).

Every approach sees the same utterances (routing.jsonl): the text, which agent the
employee was talking to (ctx), who they spoke to by name (addr) and who should answer
(route). B and C are live API calls. Run from backend/ (needs SARVAM_API_KEY and the
LLM key in .env):

    uv run python benchmarks/routing.py            # writes benchmarks/routing-results.json
"""

from __future__ import annotations

import asyncio
import json
import statistics
import sys
import time
from pathlib import Path

import aiohttp
from livekit.agents import llm

from talkims import colleagues
from talkims.agents.hr import HRAgent
from talkims.agents.inventory import InventoryAgent
from talkims.agents.primary import Call, PrimaryAgent
from talkims.agents.providers import build_llm
from talkims.platform.config import get_worker_settings

HERE = Path(__file__).parent
AGENTS = {"primary": PrimaryAgent, "inventory": InventoryAgent, "hr": HRAgent}
# What the employee and the agent said just before (follow-ups need it), for B and C alike.
HISTORY = {
    "primary": [],
    "hr": [("user", "How many leaves do I have?"),
           ("assistant", "You have 8 casual, 7 sick and 15 earned leave days left.")],
    "inventory": [("user", "How much cement is at Pune?"),
                  ("assistant", "Pune Site has 420 bags of Cement OPC 53 grade.")],
}  # fmt: skip
PRISM_URL = "https://api.sarvam.ai/v2/systemone"
PRISM_INR_PER_M_TOKENS = 4.0  # docs.sarvam.ai/api/token-factory/models/sarvam-prism


def pct(xs: list[float], p: float) -> float | None:
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(p * len(xs)))] * 1000, 2) if xs else None


# --- B: Sarvam Prism --------------------------------------------------------------------


def prism_body(item: dict) -> dict:
    c = colleagues.colleagues()
    who = {a: f"{c[a]['name']} ({c[a]['role']}; also called {', '.join(c[a]['titles'])})"
           for a in c}  # fmt: skip
    talk = "".join(f"{r}: {t}\n" for r, t in HISTORY[item["ctx"]])
    state = (
        f"Assistants: {'; '.join(who.values())}.\n"
        f"The employee is currently talking to {c[item['ctx']]['name']}.\n"
        f"{talk}employee: {item['text']}"
    )
    return {
        "model": "sarvam-prism",
        "state": state,
        "questions": {
            "route": {
                "type": "choice",
                "instructions": "Which assistant should answer the employee's last message? "
                "If the employee speaks directly to an assistant by name or title, that one. "
                "A follow-up stays with the current assistant.",
                "criteria": {
                    "primary": f"{c['primary']['name']}: greetings, general questions and "
                    "anything that is not stock or leave (salary, policies, other topics)",
                    "inventory": f"{c['inventory']['name']}: stock of materials at sites, "
                    "material requests and their status",
                    "hr": f"{c['hr']['name']}: the employee's leave balance, applying for "
                    "leave, the status of a leave request",
                },
            },
            "address": {
                "type": "choice",
                "instructions": "Is the employee, in their last message, speaking directly "
                "to one of the assistants by name or title (like 'Shruti, ...' or 'HR, ...')? "
                "Only mentioning a name ('Ravi told me', 'ask Shruti') is not speaking to it.",
                "criteria": {
                    "primary": f"speaking to {c['primary']['name']}",
                    "inventory": f"speaking to {c['inventory']['name']}",
                    "hr": f"speaking to {c['hr']['name']}",
                    "none": "not speaking to any assistant by name or title",
                },
            },
        },
    }


async def prism(http: aiohttp.ClientSession, key: str, item: dict) -> dict:
    started = time.perf_counter()
    try:
        async with http.post(
            PRISM_URL, json=prism_body(item), headers={"api-subscription-key": key}
        ) as r:
            body = await r.json(content_type=None)
            seconds = time.perf_counter() - started
            if r.status != 200:
                return {"error": f"{r.status} {body}", "seconds": seconds}
    except (aiohttp.ClientError, TimeoutError) as e:
        return {"error": type(e).__name__, "seconds": time.perf_counter() - started}
    a = body["answers"]
    addr = a["address"]["choice"]
    return {
        "route": a["route"]["choice"],
        "route_p": a["route"]["probabilities"],
        "addr": None if addr == "none" else addr,
        "tokens": body["usage"]["input_tokens"],
        "seconds": seconds,
    }


# --- C: the agents' own LLM, as in a call -------------------------------------------------


async def decide(model: llm.LLM, agent_id: str, item: dict) -> tuple[str, str]:
    """(tool called or "answered", usage) for one LLM request of agent_id."""
    agent = AGENTS[agent_id](Call())
    ctx = llm.ChatContext()
    ctx.add_message(role="system", content=agent.instructions)
    for role, text in HISTORY[item["ctx"]]:
        ctx.add_message(role=role, content=text)
    ctx.add_message(role="user", content=item["text"])
    tool, tokens = "answered", 0
    async with model.chat(chat_ctx=ctx, tools=agent.tools) as stream:
        async for chunk in stream:
            if chunk.delta and chunk.delta.tool_calls and tool == "answered":
                tool = chunk.delta.tool_calls[0].name
            if chunk.usage:
                tokens = chunk.usage.prompt_tokens + chunk.usage.completion_tokens
    return tool, tokens


async def orchestrator(model: llm.LLM, item: dict) -> dict:
    """Who answers: the current agent, unless its LLM hands off (back to Maya, who may
    then hand to a specialist)."""
    started, tokens, here = time.perf_counter(), 0, item["ctx"]
    try:
        for _ in range(2):
            tool, used = await decide(model, here, item)
            tokens += used
            if tool in ("inventory", "hr"):
                here = tool
                break
            if tool != "back_to_assistant":
                break
            here = "primary"
    except Exception as e:  # noqa: BLE001 - counted as an API failure
        return {"error": f"{type(e).__name__}: {e}", "seconds": time.perf_counter() - started}
    return {"route": here, "tokens": tokens, "seconds": time.perf_counter() - started}


# --- A: deterministic ---------------------------------------------------------------------


def deterministic(item: dict) -> dict:
    started = time.perf_counter()
    addr = colleagues.addressed(item["text"])
    return {"addr": addr, "seconds": time.perf_counter() - started}


# --- scoring ------------------------------------------------------------------------------


def score_route(items: list[dict], preds: list[str | None]) -> dict:
    ok = [p == i["route"] for i, p in zip(items, preds, strict=True)]
    false = [
        p is not None and p != i["ctx"] and p != i["route"]
        for i, p in zip(items, preds, strict=True)
    ]
    missed = [i["route"] != i["ctx"] and p == i["ctx"] for i, p in zip(items, preds, strict=True)]
    out = {"accuracy": round(sum(ok) / len(ok), 3), "false_handoffs": sum(false),
           "missed_handoffs": sum(missed), "errors": sum(p is None for p in preds)}  # fmt: skip
    for key in ("lang", "kind"):
        for v in sorted({i[key] for i in items}):
            sub = [o for i, o in zip(items, ok, strict=True) if i[key] == v]
            out[f"{key}:{v}"] = f"{sum(sub)}/{len(sub)}"
    return out


def score_addr(items: list[dict], preds: list) -> dict:
    ok = [p == i["addr"] for i, p in zip(items, preds, strict=True)]
    named = [(i, p) for i, p in zip(items, preds, strict=True) if i["addr"]]
    plain = [(i, p) for i, p in zip(items, preds, strict=True) if not i["addr"]]
    out = {
        "accuracy": round(sum(ok) / len(ok), 3),
        "explicit_found": f"{sum(p == i['addr'] for i, p in named)}/{len(named)}",
        "false_address": f"{sum(p is not None for i, p in plain)}/{len(plain)}",
    }
    for v in sorted({i["lang"] for i in items}):
        sub = [o for i, o in zip(items, ok, strict=True) if i["lang"] == v]
        out[f"lang:{v}"] = f"{sum(sub)}/{len(sub)}"
    return out


def latency(rows: list[dict]) -> dict:
    s = [r["seconds"] for r in rows if "error" not in r]
    return {"p50_ms": pct(s, 0.5), "p95_ms": pct(s, 0.95), "mean_ms": round(statistics.mean(s) * 1000) if s else None,
            "failures": sum("error" in r for r in rows)}  # fmt: skip


async def main() -> None:
    items = [json.loads(line) for line in (HERE / "routing.jsonl").read_text().splitlines()]
    settings = get_worker_settings()
    a = [deterministic(i) for i in items]
    b, c = [], []
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as http:
        key = settings.sarvam_api_key.get_secret_value()
        await prism(http, key, items[0])  # warm the connection, as in a running worker
        for n, i in enumerate(items):
            b.append(await prism(http, key, i))
            print(f"prism {n + 1}/{len(items)}", file=sys.stderr, end="\r")
    model = build_llm(settings)
    for n, i in enumerate(items):
        c.append(await orchestrator(model, i))
        print(f"llm {n + 1}/{len(items)}  ", file=sys.stderr, end="\r")

    a_addr = [r["addr"] for r in a]
    b_route = [r.get("route") for r in b]
    c_route = [r.get("route") for r in c]
    results = {
        "items": len(items),
        "llm": f"{settings.talkims_llm_provider}:{settings.talkims_llm_model}",
        "addressing": {
            "A deterministic": score_addr(items, a_addr),
            "B prism": score_addr(items, [r.get("addr", "error") for r in b]),
        },
        "routing": {
            "A alone (else stay)": score_route(items, [x or i["ctx"] for x, i in zip(a_addr, items, strict=True)]),
            "B prism alone": score_route(items, b_route),
            "C existing LLM": score_route(items, c_route),
            "A then C (proposed)": score_route(items, [x or y for x, y in zip(a_addr, c_route, strict=True)]),
            "A then B": score_route(items, [x or y for x, y in zip(a_addr, b_route, strict=True)]),
        },
        "latency": {"A": latency(a), "B prism": latency(b), "C LLM": latency(c)},
        "tokens_per_request": {
            "B prism": statistics.mean(r["tokens"] for r in b if "tokens" in r),
            "C LLM": statistics.mean(r["tokens"] for r in c if "tokens" in r),
        },
        "prism_inr_per_1000": round(
            statistics.mean(r["tokens"] for r in b if "tokens" in r) * 1000 * PRISM_INR_PER_M_TOKENS / 1e6, 4
        ),
        "rows": [i | {"A": x, "B": y, "C": z} for i, x, y, z in zip(items, a, b, c, strict=True)],
    }  # fmt: skip
    (HERE / "routing-results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1))
    print(json.dumps({k: v for k, v in results.items() if k != "rows"}, indent=1))


if __name__ == "__main__":
    asyncio.run(main())
