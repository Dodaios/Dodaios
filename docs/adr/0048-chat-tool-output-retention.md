# ADR-0048 — Old tool output in chat threads is shortened on request, never silently

**Status:** Accepted · **Date:** 2026-12-13 · **Feature:** [app-responsiveness](../features/app-responsiveness/spec.md) (R6)

## Context

`agent_chat_events` grows with every turn. On one long-running install the table
held 108,000 events in a 261 MB database, and the bulk was `tool_result`
payloads: the full text of every file read and every command's output, kept for
ever and read back whenever a thread opens. The same install had one thread of
13,918 events. Bounding what the timeline mounts (R1, R2) fixed the window
hangs; it did nothing for the file that keeps growing.

Rewriting stored history is the one change in this feature that cannot be
undone, so it follows the risky-actions rule: no silent deletion.

## Decision

1. **Opt-in, off by default.** `[memory] chat_tool_output_retention_days`
   (`0` = keep everything, the default). A positive value turns it on; a value
   under 7 is raised to 7 so a typo cannot cut last week's work. There is no
   value that means "delete everything".
2. **Shorten, never delete.** For a `tool_result` older than the window whose
   `output` is plain text over 4,000 characters, `output` becomes its first 400
   characters plus a line saying how many were removed, and the payload gains
   `output_trimmed` (the original length). Messages, tool calls, errors, seq and
   timestamps stay. Structured output (images, files) and short output are never
   touched.
3. **Background and gentle.** One daemon thread per process, started when the
   chat service is first built (not on the boot path): first sweep after two
   minutes, then daily, 200 rows per lock hold with a pause between batches, so a
   running turn keeps writing. It is idempotent: a trimmed row is under the size
   floor.
4. **No `VACUUM`.** The file keeps its size; the freed pages are reused, which
   stops the growth. Compacting is a separate, explicit action.
5. **A dry run exists** (`sweep_tool_outputs(..., dry_run=True)`) so the effect
   can be counted before anyone switches it on.

## Consequences

- A person who sets the value loses the full text of old tool output. The
  preview and the length stay; the assistant's own words, which hold the
  conclusions, are untouched.
- A thread resumed from a trimmed history feeds the model the preview, not the
  full output. Older than the window, that is the intended trade.
- The setting is a config key only; a settings screen can be added later without
  touching the sweep.

## Alternatives rejected

- **On by default after N days** — mutates every install's history without being
  asked.
- **Archive to a side file** — keeps the data but doubles the disk use the person
  was trying to recover, and needs a restore path nobody asked for.
- **Delete whole old sessions** — loses the conversation, not just its bulk.
