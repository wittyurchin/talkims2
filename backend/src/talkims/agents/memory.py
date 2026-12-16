"""Memory: what TalkIMS remembers of the recognised employee, from the transcripts it
already keeps (their own lines of earlier calls; api: /api/conversations/memory and
/search). References said in those calls (like PO-0012) come with them.

Loaded only for a recognised voice, by employee id, never by a name the caller says. It
goes into the speaker note (Call.note), so every colleague has it, and it is replaced,
not added to, when someone else starts speaking. Statuses are never taken from it: the
inventory and HR colleagues read them live from InvenTree and Horilla.
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

MEMORY_RULES = """\
Use this memory like a colleague would: only when it helps, briefly, never reciting it. \
Never say from memory whether a request is pending, approved or done: old calls may be \
out of date, and the inventory and HR colleagues check the live records. If the employee \
says "that request" and you can't tell which one, ask a short question. For more about \
an earlier conversation, use the earlier_calls tool."""


def _lines(call: dict, them: str, us: str) -> str:
    return " / ".join(f"{them if x['role'] == 'user' else us}: {x['text']}" for x in call["lines"])


def memory_note(last_call: dict | None, name: str) -> str:
    """The memory part of the speaker note, or "" if there is nothing to remember."""
    if not last_call:
        return ""
    today = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%A %d %B %Y")
    return (
        f"Memory of {name} (today is {today}). Your last call with them, on "
        f"{last_call['day']}: {_lines(last_call, 'They', 'You')}\n{MEMORY_RULES}"
    )


def earlier_calls_text(found: list[dict]) -> str:
    """The api's search result, as the earlier_calls tool's answer."""
    if not found:
        return "Nothing about that in earlier calls with this employee."
    return "\n".join(f"{c['day']}: {_lines(c, 'Employee', 'TalkIMS')}" for c in found)
