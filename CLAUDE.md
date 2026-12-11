# CLAUDE.md

TalkIMS is a **hackathon project**. The goal is a demo that proves the idea works: an employee talks to an AI assistant from a phone, and it answers about their organisation. Judges see a working demo, not architecture.

## Product Direction

Read [product.md](product.md) before making product or architecture decisions.
It defines the product vision, hackathon scope, priorities and non-goals.
Keep implementation aligned with it. Do not expand scope without a clear
demonstration need.

## Write less code

- **The demo decides.** Before writing anything, ask: will this show up in the demo, or is the demo broken without it? If neither, don't build it.
- **Glue, don't build.** Connect existing pieces (LiveKit Cloud, LiveKit Agents, Sarvam, Gemini/Claude, FastAPI, PostgreSQL) and use their built-in features and defaults. Don't write our own version of something a library or service already does.
- **Smallest working version first.** One file before a module tree. A function before a class. A constant before a setting. Seed data before an admin screen. Add more only when the demo needs it.
- **No future-proofing.** No abstractions with one caller, no config knobs nobody turns, no "phase 2" hooks, no contracts for code that doesn't exist yet.
- **Security: the basics only.** Keep secrets on the server, hash PINs, and check permissions in backend code, never in the LLM. Skip defence-in-depth extras unless asked.
- **Tests cover the demo path.** A few tests that prove the main flow works. Not exhaustive suites.
- **Docs stay short.** The README holds the run steps. Add a doc only if someone needs it to run the demo.
- **Ask before anything big.** If a task looks like it needs more than a few hundred lines, propose the smallest version and check first.
- **The blueprint shows direction.** `docs/architecture/TalkIMS-Architecture-Blueprint.md` is the direction, not a checklist to implement in full.

## How to work here

- Run commands yourself (installs, migrations, seeds, tests, servers) and report what happened. Don't hand the user commands to run.
- Each git worktree has its own database. `TALKIMS_DATABASE_NAME` defaults to a name derived from the checkout; `uv run python -m talkims.identity.seed` creates, migrates and seeds it.
- Worktrees can run their servers at the same time: `.claude/launch.json` takes free ports from the launcher (`PORT`), the web proxy follows the API's port (`.run/api-port`), and the agent name is per worktree. `.worktreeinclude` copies `.env` into new worktrees.
- Work in parallel worktrees stays separate: don't edit files another worktree's task owns.
- Report briefly: what works now, how to see it, and what's missing.
