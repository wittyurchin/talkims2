# ruff: noqa: E501
"""Routing benchmark: the router against the old LLM handoffs, on the same test turns.

test.jsonl was written and labelled independently of the router (it never saw its
instructions); stt.jsonl is the same turns spoken and transcribed (speech.py).

    uv run python benchmarks/routing/run.py router [model ...]   # writes rows-router-<model>.json
    (rows-router-<model>@heldout.json: the first run, before anything was changed after
    looking at test results; the other files ran after the change noted in the README)
    PYTHONPATH=<main's backend/src> uv run python benchmarks/routing/run.py baseline
    uv run python benchmarks/routing/run.py score                # writes results.json

"router" runs the router on the clean text and on the STT text. "baseline" runs the old
design (commit 4a28e11: the talking agent's LLM calls a handoff tool, a specialist hands
back to the primary agent first) on the STT text; it must import that commit's code.
Each request is timed to its first chunk that shows the decision (a tool call or words).
"""

from __future__ import annotations

import asyncio
import json
import math
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).parent
# USD per million text tokens (input, output), Standard tier, from
# aistudio.google.com/docs/pricing on 2026-12-12. Billing is the final word.
PRICE = {"gemini-3.5-flash-lite": (0.30, 2.50), "gemini-3.1-flash-lite": (0.25, 1.50)}


def load() -> list[dict]:
    items = [json.loads(line) for line in (HERE / "test.jsonl").read_text().splitlines()]
    stt = {}
    if (HERE / "stt.jsonl").exists():
        stt = {r["id"]: r for r in map(json.loads, (HERE / "stt.jsonl").read_text().splitlines())}
    return [i | {"stt": stt.get(i["id"], {}).get("stt"), "stt_od": stt.get(i["id"], {}).get("stt_od")}
            for i in items]  # fmt: skip


def answerer(decision: str, capability: str, active: str) -> tuple[str, str]:
    """(who answers, the general colleague's note) for a gold label."""
    if decision == "continue":
        return active, ""
    if decision == "switch":
        return capability, ""
    return "general", decision  # clarify / unsupported


# --- the router ---------------------------------------------------------------------------


async def run_router(models: list[str]) -> None:
    from talkims import router
    from talkims.platform.config import get_worker_settings

    settings = get_worker_settings()
    items = load()
    for model in models:
        settings.talkims_router_model = model
        key = settings.router()["api_key"]
        await router.route("hi", "general", router.Task(), [], api_key=key, model=model)  # warm
        rows = []
        for n, i in enumerate(items):
            row = {"id": i["id"]}
            inputs = {"clean": i["text"], "stt": i["stt"], "stt_od": i["stt_od"]}
            for name, text in inputs.items():
                if not text:
                    continue
                task = router.Task(i["active"], i["task"].get("intent"), i["task"]["state"])
                r = await router.route(
                    text, i["active"], task, [tuple(h) for h in i["history"]],
                    api_key=key, model=model, timeout=5.0,
                )  # fmt: skip
                act = router.policy(r, i["active"])
                note = {router.CLARIFY: "clarify", router.UNSUPPORTED: "unsupported"}.get(
                    act.note, ""
                )
                d = r.decision
                row[name] = {
                    "answerer": act.capability, "note": note, "seconds": r.seconds,
                    "valid": d is not None, "error": r.error, "usage": r.usage,
                    "decision": d.model_dump() if d else None,
                }  # fmt: skip
            rows.append(row)
            print(f"{model} {n + 1}/{len(items)}", file=sys.stderr, end="\r")
        (HERE / f"rows-router-{model}.json").write_text(
            json.dumps(rows, ensure_ascii=False, indent=1)
        )


# --- the old design (commit 4a28e11) ------------------------------------------------------


async def run_baseline() -> None:
    import aiohttp
    from livekit.agents import llm

    from talkims.agents import primary
    from talkims.agents.providers import build_llm
    from talkims.platform.config import get_worker_settings

    assert hasattr(primary.PrimaryAgent, "inventory"), "baseline needs commit 4a28e11's code"
    from talkims.agents.hr import HR_INSTRUCTIONS, HRAgent
    from talkims.agents.inventory import INVENTORY_INSTRUCTIONS, InventoryAgent

    settings = get_worker_settings()
    model = build_llm(settings)
    async with aiohttp.ClientSession() as http:  # what the old on_enter added
        async with http.get(f"{settings.talkims_api_url}/api/inventory") as r:
            cat = await r.json()
    items_line = "; ".join(f"{i['name']} (in {i['unit']})" for i in cat["items"])
    today = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%A %d %B %Y")
    agents = {
        "general": (primary.PrimaryAgent, primary.PRIMARY_INSTRUCTIONS),
        "inventory": (InventoryAgent, f"{INVENTORY_INSTRUCTIONS}\nItems: {items_line}.\n"
                      f"Sites: {', '.join(cat['sites'])}."),
        "hr": (HRAgent, f"{HR_INSTRUCTIONS}\nToday is {today}."),
    }  # fmt: skip

    async def first(agent_id: str, item: dict, text: str) -> tuple[str, float]:
        """The first thing the agent's LLM does: a tool's name, or "answered"."""
        cls, instructions = agents[agent_id]
        ctx = llm.ChatContext()
        ctx.add_message(role="system", content=instructions)
        for role, said in item["history"]:
            ctx.add_message(role="user" if role == "user" else "assistant", content=said)
        ctx.add_message(role="user", content=text)
        started = time.perf_counter()
        async with model.chat(chat_ctx=ctx, tools=cls(primary.Call()).tools) as stream:
            async for chunk in stream:
                if chunk.delta and chunk.delta.tool_calls:
                    return chunk.delta.tool_calls[0].name, time.perf_counter() - started
                if chunk.delta and chunk.delta.content and chunk.delta.content.strip():
                    return "answered", time.perf_counter() - started
        return "answered", time.perf_counter() - started

    rows = []
    for n, i in enumerate(load()):
        text, here, seconds, steps = i["stt"], i["active"], 0.0, []
        try:
            tool, s = await first(here, i, text)
            seconds, steps = s, [tool]
            if tool == "back_to_assistant":  # the old hop through the primary agent
                here = "general"
                tool, s = await first(here, i, text)
                seconds, steps = seconds + s, [*steps, tool]
            if tool in ("inventory", "hr"):
                here = tool
            row = {"answerer": here, "note": "", "seconds": seconds, "steps": steps, "valid": True}
        except Exception as e:  # noqa: BLE001 - counted as a failure
            row = {
                "answerer": i["active"],
                "note": "",
                "seconds": None,
                "valid": False,
                "error": str(e),
            }
        rows.append({"id": i["id"], "stt": row})
        print(f"baseline {n + 1}", file=sys.stderr, end="\r")
    (HERE / "rows-baseline.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))


# --- scoring ------------------------------------------------------------------------------


def wilson(k: int, n: int) -> list[float]:
    if not n:
        return [0.0, 0.0]
    p, z = k / n, 1.96
    c = (p + z * z / (2 * n)) / (1 + z * z / n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return [round(c - h, 3), round(c + h, 3)]


def rate(xs: list[bool]) -> str:
    return f"{sum(xs)}/{len(xs)} ({sum(xs) / len(xs):.1%})" if xs else "-"


def pct(xs: list[float], p: float) -> int | None:
    xs = sorted(x for x in xs if x is not None)
    return round(xs[min(len(xs) - 1, int(p * len(xs)))] * 1000) if xs else None


def score_one(items: list[dict], rows: dict, key: str, model: str | None) -> dict:
    pairs = [(i, rows[i["id"]][key]) for i in items if key in rows.get(i["id"], {})]
    gold = {
        i["id"]: answerer(i["gold"]["decision"], i["gold"]["capability"], i["active"])
        for i, _ in pairs
    }
    ok = [p["answerer"] == gold[i["id"]][0] for i, p in pairs]
    strict = [(p["answerer"], p["note"]) == gold[i["id"]] for i, p in pairs]
    stays = [(i, p) for i, p in pairs if gold[i["id"]][0] == i["active"]]
    moves = [(i, p) for i, p in pairs if gold[i["id"]][0] != i["active"]]
    out = {
        "items": len(pairs),
        "answerer_accuracy": rate(ok), "answerer_accuracy_95ci": wilson(sum(ok), len(ok)),
        "strict_accuracy (answerer + clarify/unsupported note)": rate(strict),
        "false_handoff_rate": rate([p["answerer"] != i["active"] for i, p in stays]),
        "missed_handoff_rate": rate([p["answerer"] == i["active"] for i, p in moves]),
        "task_continuation_accuracy": rate([p["answerer"] == i["active"] for i, p in stays
                                            if i["task"]["state"] in ("awaiting_reply", "in_progress")]),
        "schema_validity": rate([p["valid"] for _, p in pairs]),
        "latency_ms": {"p50": pct([p["seconds"] for _, p in pairs], 0.5),
                       "p95": pct([p["seconds"] for _, p in pairs], 0.95)},
    }  # fmt: skip
    if pairs and "decision" in pairs[0][1]:
        clar_gold = [i["gold"]["decision"] == "clarify" for i, _ in pairs]
        clar_pred = [p["note"] == "clarify" for _, p in pairs]
        tp = sum(g and q for g, q in zip(clar_gold, clar_pred, strict=True))
        out["clarify_precision"] = f"{tp}/{sum(clar_pred)}"
        out["clarify_recall"] = f"{tp}/{sum(clar_gold)}"
        out["intent_accuracy"] = rate([bool(p["decision"]) and p["decision"]["intent"] == i["gold"]["intent"]
                                       for i, p in pairs])  # fmt: skip
        usage = [p["usage"] for _, p in pairs if p.get("usage")]
        if usage and model in PRICE:
            tin = statistics.mean(u["input"] for u in usage)
            tout = statistics.mean(u["output"] or 0 for u in usage)
            out["tokens_per_request"] = {"input": round(tin), "output": round(tout)}
            out["usd_per_1000_requests"] = round(
                (tin * PRICE[model][0] + tout * PRICE[model][1]) / 1000, 4
            )
    if pairs and "steps" in pairs[0][1]:
        out["llm_requests_to_decide"] = round(
            statistics.mean(len(p.get("steps", [])) for _, p in pairs), 2
        )
    for field in ("lang", "category"):
        for v in sorted({i[field] for i, _ in pairs}):
            sub = [o for (i, _), o in zip(pairs, ok, strict=True) if i[field] == v]
            out[f"{field}:{v}"] = rate(sub)
    return out


def score() -> None:
    items = load()
    results = {"test_items": len(items), "systems": {}}
    for path in sorted(HERE.glob("rows-*.json")):
        name = path.stem.removeprefix("rows-")
        rows = {r["id"]: r for r in json.loads(path.read_text())}
        model = name.removeprefix("router-").split("@")[0] if name.startswith("router-") else None
        for key in ("clean", "stt", "stt_od"):
            sub = [i for i in items if key != "stt_od" or i["lang"] == "od"]
            if any(key in r for r in rows.values()):
                results["systems"][f"{name} [{key}]"] = score_one(sub, rows, key, model)
    (HERE / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1))
    print(json.dumps(results, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    what = sys.argv[1]
    if what == "router":
        asyncio.run(run_router(sys.argv[2:] or ["gemini-3.5-flash-lite"]))
    elif what == "baseline":
        asyncio.run(run_baseline())
    else:
        score()
