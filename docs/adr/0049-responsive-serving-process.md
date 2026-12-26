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

### 6. Out of process

19. **CPU-heavy reads leave the serving process.** Items 1–5 make the work
    small; what stays pure Python still holds the interpreter lock, and a
    thread does not free it for the loop. With twenty busy agents the pull
    request status reader (`session_branches`) walked every thread record
    from its first event on each read. Even with the parse memo of PR #2585
    a ready request then waited 338 ms at p95 (1.7 s at worst) on a Windows
    machine. Three parts:

    - **Measured all the time.** `core/loop_watchdog.py` also asks the loop,
      twice a second from its sampler thread, to run a callback, and keeps how
      long it waited (`perf_counter`, so Windows timer steps do not round it).
      `GET /api/diagnostics/event-loop-lag` shows the last two minutes under
      `recent` (p50, p95, maximum). One watchdog runs per serving loop, in
      desktop, headless and browser mode (`ensure_watching`).
    - **Guarded in CI.** `tests/unit/agentic_ide/test_busy_agents_keep_clicks_quick.py`
      drives twenty fake threads of 1,500 recorded shell calls each, growing
      by three calls a second, through the real status reader and worker. It
      fails when loop lag or a click exceeds 100 ms at p95, or when fewer
      than half the boards were read again. The same load with the reader in
      process is a `slow` test that is expected to miss the budget.
    - **The status evidence reader runs in a worker process**
      (`agentic_ide/evidence_worker.py`, `evidence_worker_client.py`). It
      follows the PTY and turn host pattern (`python -m <module>`, a private
      flag in a frozen build) but lives exactly as long as the app: it talks
      over its standard pipes and ends when its input closes. The worker runs
      the unchanged `session_branches.local_evidence` with its caches and
      answers the small evidence record; CLI transcripts, sub-agent records
      and folder lookups are read there. Git and GitHub calls stay in the app:
      they wait on processes and sockets, not the lock. For a thread's own
      record the app sends only rows after the last sequence number it sent
      (`PaneBranchRecord.events_after`), tool calls and results only; a
      `conversation_cleared` row drops what came before, and a cursor the
      worker does not hold is answered with `resend`. Whenever the worker
      cannot answer, the app reads in process as before; after three failed
      starts it stops trying until the next app start. The WebServer enables
      it from a pool thread; the process starts on the first status read.

    | Twenty busy agents, 12 s | Loop lag p95 | Max | Boards read again |
    |---|---|---|---|
    | Reader in process, with the #2585 memo | 338 ms | 1,713 ms | 20 of 20 |
    | Reader in process, without the memo | 4 ms | 89 ms | 0 of 20 |
    | Reader in the worker | 18 ms | 37 ms | 20 of 20 |

    Without the memo the loop looks quiet on Windows because folder
    resolution waits on the file system without the lock, and the reads never
    finish; the guard fails on its freshness check then.

    Still in the serving process, measured with one thread each while the
    watchdog measured the loop (loop lag p95 / max while it runs): a kept
    transcript log is deep-copied on every read (`transcript_rows._log_copy`,
    72 ms per 12,000 events, 48 / 78 ms); a handoff snapshot scans every file
    for secrets with regular expressions (`handoff_workspace.sensitive`,
    658 ms per 2 MB, 221 / 617 ms; a whole `collect` blocked up to 1.5 s);
    voice-call marks walk the lead conversation each time it opens
    (`archived_speech.mark_archived_speech`, 122 ms per 18,300 events,
    46 / 72 ms). Wake-word scoring costs 11 ms per second of audio in NumPy,
    which releases the lock (0.4 ms p95), and stays. Next, in this order:
    parse only new events in the worker too (fold each into the previous
    evidence; `tool_runs` keeps open calls as state), stop deep-copying kept
    transcript logs, move handoff snapshots to the worker pattern, and read
    only the voice turns for call marks. Title and transcript tailing join the
    worker once items 1–5 and 22 no longer leave them cheap enough.

### 7. Measured after items 1-18 (follow-up)

A profile of the live backend after PR #2599 (idle, 30 s, interpreter-lock
samples) and a code audit found the remaining work. Each item is one change
with its own measurement.

20. **Native audio polling.** The wake echo reference read loopback audio
    through a library that polls the device about every millisecond and takes
    the interpreter lock on each poll: 67% of lock samples at idle. Sleep most
    of a block between reads and read on at once when a block is already
    waiting (device polls 627/s -> 25/s).
21. **Global hotkey polling.** The hotkey checker rebuilds every chord and a
    138-key exclusion list in Python on every 50 ms tick (about 5%). Sample
    the union of chord keys once per tick and run the full matcher only while
    a chord key is down.
22. **Title path resolution.** `cli_title` still globs CLI folders when it
    resolves a record's path (about 6%), on misses and on records that name no
    title yet. Resolve again only when the search root changed; a path that
    embeds the session id never moves once found.
23. **CLI registry at boot.** Every restart probes about forty CLIs in
    subprocesses (up to 44 s), outside the boot queue, with results kept only
    in memory. Persist the last results (status only, no secrets), show them at
    once, and re-probe late through the boot queue.
24. **First-screen JavaScript.** The window is served over HTTP/1.1, six
    requests at a time, and a start loads about 190 JS files in a dynamic
    import waterfall. Bundle what every start needs into a few preloaded
    chunks; keep heavy, rarely used views lazy. Done: `START_GROUPS` in
    `vite.config.ts` puts the lazy parts every start renders into three
    files by use (chat, shell, idle warm-up). A cold start asks for 15 JS
    files instead of 133, and the start's API calls wait 181 ms instead of
    445 ms for a connection (p90, median of five starts each).
25. **Chat store growth.** The chat store is 973 MB; tool results are 683 MB
    of it, and 1,638 outputs over 64 KB hold 369 MB. Store large outputs as
    compressed files referenced from the row, read them back transparently,
    and migrate old rows in small batches. Nothing is deleted or truncated.
26. **Clocks.** `time.monotonic()` ticks in 15.6 ms steps on Windows. Short
    waits and latency checks use `time.perf_counter()`.

## Consequences

- Idle agents cost close to nothing; the cost of a busy agent is the bytes it
  writes.
- Caches keyed by mtime and size can miss a rewrite that keeps both. Every
  such cache also expires on a slow clock, so the worst case is a late title.
- Polling stays as the fallback for a dead socket, so a broken connection
  degrades to the old behaviour instead of a frozen view.
