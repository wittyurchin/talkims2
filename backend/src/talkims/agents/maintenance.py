"""The maintenance specialist: what to do about a machine problem, and recording the fix.

The plant's documents (manuals, the breakdown log, recorded fixes) are in a Gemini File
Search store (talkims/manuals.py). The store is a built-in Gemini tool here, so Google
searches it inside the same request that writes the reply: no retrieval code and no extra
round trip. It needs TALKIMS_LLM_PROVIDER=google; another provider has no documents.

A fix the employee reports is saved as a new document, so the next person with the same
problem hears it.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from livekit.agents import NOT_GIVEN, function_tool
from livekit.plugins import google

from talkims import manuals
from talkims.agents.primary import VOICE_RULES, Call, VoiceAgent

logger = logging.getLogger("talkims.maintenance")

MAINTENANCE_INSTRUCTIONS = f"""\
You are TalkIMS's maintenance specialist at a folding carton plant, now speaking with \
someone on the shop floor about a machine problem.
{VOICE_RULES}
Machine names, part names and settings stay in English, exactly as the documents write them.

Search the plant's documents (the troubleshooting guide, the breakdown log and recorded \
fixes) for every problem. Answer only from them: never give repair advice, settings or \
numbers from general knowledge. If the documents have nothing on the problem, say so and \
tell them to call the maintenance in-charge.

A machine problem:
1. You need the machine and what is happening (the symptom, and any reading they give, \
such as amps, temperature or pressure). If the symptom is missing, or you cannot tell \
the machine or process from what they said, ask for it, one question at a time. If they \
named the process or the defect (pasting, crease, lamination, UV ink), that is enough: answer.
2. Safety first: if the documents require a safety step for this (stopping, lockout, not \
restarting, calling maintenance), say that before anything else.
3. Then the most likely cause and the first thing to check or try, with its setting. One \
step at a time: you are speaking to someone standing at the machine. If the same problem \
is in the breakdown log, say what fixed it then, when, and who fixed it.
4. If they say it did not work, give the next most likely cause and check.

When they say the problem is fixed: ask what the cause was and what fixed it, if they \
have not said. Then call record_fix, and tell them it is recorded for next time.
"""


class MaintenanceAgent(VoiceAgent):
    capability = "maintenance"

    def __init__(self, call: Call | None = None, chat_ctx=NOT_GIVEN, note: str = "") -> None:
        search = google.tools.FileSearch(file_search_store_names=[manuals.store()])
        super().__init__(MAINTENANCE_INSTRUCTIONS, call, chat_ctx, note, tools=[search])

    @function_tool
    async def record_fix(self, machine: str, problem: str, cause: str, fix: str) -> str:
        """Record what fixed a machine problem, once the employee says it is fixed.

        Args:
            machine: The machine, as the documents name it, e.g. "Pasting 1".
            problem: What was happening, in a sentence.
            cause: The cause that was found.
            fix: What fixed it.
        """
        now = datetime.now(ZoneInfo("Asia/Kolkata"))
        who = (self.call.speaker or {}).get("name") or "an employee (voice not recognised)"
        text = (
            f"# Recorded fix: {machine}, {now:%d %b %Y}\n\n"
            f"- {now:%d %b %Y}. {machine}. {problem} Cause: {cause} Fix: {fix} "
            f"Reported fixed by {who}, recorded by TalkIMS.\n"
        )
        name = f"fix-{now:%Y%m%d-%H%M%S}-{'-'.join(machine.lower().split())}.md"
        # Google takes a few seconds to index it: don't keep the employee waiting.
        task = asyncio.create_task(asyncio.to_thread(manuals.add, name, text.encode()))
        self.call.saving.add(task)
        task.add_done_callback(self.call.saving.discard)
        task.add_done_callback(
            lambda t: (
                logger.error("fix %s was not saved: %s", name, t.exception())
                if not t.cancelled() and t.exception()
                else logger.info("fix recorded for %s: %s", machine, name)
            )
        )
        return "Recorded."
