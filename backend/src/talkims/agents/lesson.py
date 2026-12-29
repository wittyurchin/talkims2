"""The spoken lesson: the general colleague teaches a first-time employee how to use TalkIMS
by having them do each thing once, by voice, for a worker who may not read.

It is practice: while a lesson is on, turns are not routed (primary.VoiceAgent), so no
specialist and no business tool takes part, and nothing reaches InvenTree or Horilla. The
step is kept here in code (Call.lesson); the LLM only speaks it and says when it was done.
"""

from __future__ import annotations

from livekit.agents import ToolError, function_tool

from talkims import colleagues

# What the employee learns, in order: (what to do, when it counts as done).
STEPS = (
    (
        "Asking. Tell them they can ask the way they would ask a colleague, in their own "
        "language, and to try it now: ask what is to be made today.",
        "they ask what is to be made, or about the stock of any item. Then, without "
        "giving any order, item or number, say that in a real call {inventory} answers "
        "with the live orders and stock.",
    ),
    (
        "Saying yes. Tell them nothing is ever saved until they say yes. Ask them to try "
        "reporting production: say that they made 100 boxes. When they do, read it back "
        "in one sentence ('100 boxes made, shall I save it?') and wait.",
        "they clearly say yes (yes, haan, kar do) to your read-back.",
    ),
    (
        "Saying no. Tell them that if you ever read something back wrong, a no stops it. "
        "Then read back a wrong report on purpose ('500 boxes made, shall I save it?') "
        "and wait.",
        "they clearly say no (no, nahi, galat hai). Then say nothing was saved.",
    ),
    (
        "The PIN. Tell them that before anything real is saved (a production report, a "
        "material request or a leave application), the colleague asks once in the call "
        "for their 6-digit PIN, which they can say or type on the keypad. Do not ask for "
        "a PIN now. Ask if that is clear.",
        "they say it is clear.",
    ),
)

OVER = (
    "The lesson is over. Tell them they are ready, that {inventory} handles stock, "
    "material requests and production and {hr} handles leave, and that from now on "
    "everything is real. Then ask what they need."
)
STOPPED = "The lesson is stopped; from now on everything is real. Ask what they need."


def _names(text: str) -> str:
    return text.format(inventory=colleagues.name("inventory"), hr=colleagues.name("hr"))


def step_note(step: int) -> str:
    """What the LLM is told on every turn of a lesson: the step, and what to do with it."""
    do, done = STEPS[step]
    return _names(
        f"Practice lesson, step {step + 1} of {len(STEPS)}. Nothing in it is real: never "
        "say anything was saved or sent, and never give a stock, order or leave figure. One "
        f"or two short sentences per reply.\n{do}\nThe step is done when {done} As soon "
        "as it is done, call lesson_step_done and say what it returns. If they said "
        "something else, tell them kindly what to say and let them try again. If they "
        "want to stop or skip the lesson, call stop_lesson."
    )


class Teaches:
    """For the general colleague: the lesson's tools."""

    @function_tool
    async def start_lesson(self) -> str:
        """Start the short spoken practice lesson on how to use TalkIMS. Call when the
        employee asks how to use it, how to speak to it, or to be taught or shown."""
        self.call.lesson = 0
        return (
            f"Say in one sentence that this is a short practice in {len(STEPS)} steps "
            f"and nothing in it is real. Then:\n{step_note(0)}"
        )

    @function_tool
    async def lesson_step_done(self) -> str:
        """The employee did the current step of the lesson: go to the next one."""
        if self.call.lesson is None:
            raise ToolError("No lesson is running.")
        self.call.lesson += 1
        if self.call.lesson == len(STEPS):
            self.call.lesson = None
            return _names(OVER)
        return f"Praise them in a word or two. Then:\n{step_note(self.call.lesson)}"

    @function_tool
    async def stop_lesson(self) -> str:
        """Stop the lesson because the employee wants to skip or leave it."""
        self.call.lesson = None
        return STOPPED
