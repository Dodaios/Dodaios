# ADR-0049 — The serving process stays responsive with twenty agents

**Status:** Accepted · **Date:** 2026-12-16

## Context

With about twenty coding agents at work, a click in the desktop app took
seconds to answer. One Python process serves the window and also runs every
watcher, reader and poller, and it does all of that under one interpreter
lock. When the background work grows with the number of agents, requests
wait. PR #2585 fixed the worst case: the pull request status reader parsed
every shell history again whenever one grew. A profile taken after that fix,
plus a code audit, found more work of the same shape:

- **Full re-reads instead of increments.** `task_state` reads the last 512 KB
  of every working pane's transcript every two seconds and parses all of it.
  `/recaps` and `/state` walk every pane's whole scrollback on each poll.
- **Unguarded title reads.** `cli_title` globs CLI folders, opens SQLite and
  parses whole JSON files on every check, has no negative cache, and the
  thread list parses the account store twice per thread per request. This
  was about 19% of interpreter time.
- **Fan-out from the window.** The sidebar sends one GitHub status request and
  one done-gate request per thread, each polled every 15–20 s, and several
  views poll every 4–10 s while the WebSocket is already connected. A start
  sends about 250 requests.
- **Boot pile-up.** Work released by the wake-model gate starts together:
  brain build, ambient loops, route imports, realtime warm-up, a file index
  walk per restored workspace, the board aggregator and a sweep of a blob
  folder that can hold 90,000 files.

## Decision

Background work scales with **change**, not with the number of agents. A
request never waits on work it did not ask for. The work list, in order:

### 1. Read only what changed (backend)

1. `task_state`: tail transcripts by offset, keep the folded state and feed
   only new lines. Cache the resolved transcript path per session id.
2. `cli_title`: gate every read on the record's size and mtime. Add a
   negative cache with backoff for missing records and empty lookups. Resolve
   paths once. Parse shared files (the Antigravity metadata cache) once per
   mtime. `read_session_title_now` respects the in-flight read.
3. Account store: cache the parsed store by mtime, so a thread list does not
   parse it per row.
4. Mid-turn title watchers stop polling once a title is kept or after a
   bounded number of misses.
5. Scrollback: cache `transcript.lines()` and the recap per pane by an output
   generation counter. `/recaps`, `/state` and the notification sweep do no
   work for a pane that printed nothing new.

### 2. Ask once, push the rest (window ↔ backend)

6. One batched endpoint answers GitHub status and the done gate for many
   threads. The sidebar polls it once instead of once per row.
7. While the WebSocket is live, IDE state, the project feed and similar views
   take socket events. HTTP polling stays as a slow fallback (30 s or more).
8. `/api/ui/bootstrap` grows into the first-screen snapshot, replacing the
   separate first-second reads.

### 3. Keep the boot path empty

9. Boot work released by the wake-model gate runs through one queue, one item
   at a time with gaps, by priority: the brain first (handed in when the gate
   opens, not after the ambient loops), then the ambient loops, MCP and
   workflows, then route imports and registry scans, then file-index walks.
10. The workspace file index is built when it is first needed, or queued
    last after the boot gate, never one walk per restored workspace at a
    fixed 2 s.
11. The board aggregator and the screenshot sweep wait before their first run.

### 4. Never block the loop on shared state

12. Chat store reads (`turn_terminal`, `permission_override`, `thread_owner`,
    `queued_message`, `sessions_on` and the rest that use the writer
    connection today) move to the read connections, one per thread, and
    never wait on the write lock.
13. Streamed chat events go through one writer thread with a queue and one
    commit per batch (about 50 ms), instead of a worker hop, a lock and a
    commit per event. The vault-owner lookup stays on the loop.
14. Whole-history `list_events` calls on the loop (question answers, stop,
    incoming agent messages, goal loop, fork) use targeted SQL off the loop.
15. Terminal output is fed to its emulators in coalesced batches (every
    100–250 ms per pane), not per chunk, and only one emulator keeps the
    full state.
16. Git, GitHub and done-gate routes run under their own capacity limiter
    with a short per-folder cache, so polling cannot fill the worker pool
    that click handlers share.

### 5. Prove it and keep it proved

17. A test drives twenty simulated agents (fakes under `tests/fakes/`) and
    fails when a state, thread-list or recap request exceeds its budget, or
    when the background work per tick grows with idle agents.
18. The loop watchdog reports any blocking call over 100 ms with its stack.

### 6. Out of process (follow-up)

19. Transcript and title tailing move into one helper process that watches
    the CLI folders and sends small events. This is tracked by the task
    "move background work out of the serving process"; items 1–5 make that
    move smaller because the work they leave is already incremental.

## Consequences

- Idle agents cost close to nothing; the cost of a busy agent is the bytes it
  writes.
- Caches keyed by mtime and size can miss a rewrite that keeps both. Every
  such cache also expires on a slow clock, so the worst case is a late title.
- Polling stays as the fallback for a dead socket, so a broken connection
  degrades to the old behaviour instead of a frozen view.
