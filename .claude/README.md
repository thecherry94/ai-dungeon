# `.claude/` — Claude Code Project Config

This directory configures Claude Code's behavior when working on the Catacombs project. It only takes effect when Claude Code is launched from this project's root directory.

## Files

### `settings.json` — Permissions + Hooks

**Permissions** — pre-allowed / pre-denied commands so Claude doesn't constantly ask for permission on routine operations (running Python, git diffs, etc.) while blocking sensitive reads (API keys, save files).

**Hooks:**

| Hook | Event | What it does |
|------|-------|--------------|
| `SessionStart` | On session start | Injects project context so Claude is primed with "this is the Catacombs project, read the docs, keep them in sync" |
| `PreCompact` | Before context compaction | **The important one.** Injects a detailed checklist reminding Claude to update `CLAUDE.md` and `ARCHITECTURE.md` BEFORE the compaction erases the context needed to do so accurately. Prevents the "next Claude instance starts with stale docs" failure mode. |
| `Stop` | After every turn | Runs `git diff HEAD --numstat` to count changed lines. If 50+ lines of `.py`/`.tcss`/`.txt` changed but `CLAUDE.md`/`ARCHITECTURE.md` are untouched, shows a `[Doc drift]` warning in the UI. Only fires when there's actual drift — won't nag if docs are current. |

### `settings.local.json` — Auto-generated (gitignored)

Created by Claude Code when you accept ad-hoc permission prompts during a session. Safe to delete. Do NOT commit this — it accumulates noise.

### `commands/`

Project-scoped slash commands.

- **`/update-docs`** — Reviews recent code changes and updates `CLAUDE.md` + `ARCHITECTURE.md` to match. Use manually whenever you want to force a doc sync, or when the `Stop` hook complains about drift.
- **`/sanity-check`** — Runs import checks, schema round-trip, and fallback world load. Fast way to catch broken imports or schema changes without launching the TUI.

## Editing hooks

Run `/hooks` from inside Claude Code to inspect, edit, or disable any of the hooks interactively. Hooks defined in this file merge with `~/.claude/settings.json` — they don't replace global hooks, they add to them.

## Why hooks instead of memory

Claude's memory system remembers preferences and context across conversations, but it cannot *trigger actions*. Only a hook configured in `settings.json` can make something happen automatically in response to an event (compaction, session start, tool use, etc.). The harness executes hooks — not Claude — so they run even if Claude forgets.
