---
status: Draft
owner: "GVRO"
reviewers: ["Tech Lead"]
updated_at: "2026-12-13"
feature_size: "L"
---

# Spec — app-responsiveness

## 1. Context and evidence

The owner reported (2026-12-13, scheduled message) that Dodaios "feels very
slow". A scanner run against the live install on the owner's machine
(the checkout under `IdeaProjects/Dodaios`, `data/jarvis_desktop*.log`,
`data/agent_chat.db`, process list) found five independent, measurable
problems. None of them is speculative: each has a count or a stack in the
logs below.

### 1.1 The thread timeline renders every event — the window hangs and is killed

`dodaios/ui/web/frontend/src/components/agentic/threads/ThreadTimeline.tsx`
ends with `{shown.map((item) => <ItemView .../>)}` (line ~1288). There is no
virtualization and no windowing: every timeline item mounts at once. The
`OPENING_TAIL` slice (line ~1217) only delays the full render by one
`requestAnimationFrame` + `startTransition`; it does not limit it.

Evidence in `data/jarvis_desktop.log` (2026-12-13, ~4 h window):

- 8 × `Desktop window was hung — reloaded it` /
  `ended web-view renderer pid=… (97–114 % CPU)`.
- The watchdog's JS stacks point into the `ThreadTimeline-*.js` chunk:
  a markdown-to-text strip (`Zde`, `replace(/```[\s\S]*?```/g, …)`), a
  per-message measurement component (`Ed`/`ba(e)`), and `trace_report`
  telemetry (`ot(...)`) being built **inside render** (`useMemo` frames in
  the same stacks).
- 2 × `UI thread STALLED for 1037 ms` / `1525 ms` (`diagnostics_routes`).

The data makes the hang plausible: `data/agent_chat.db` holds
**108,791 events across 83 sessions** (261 MB); the largest session has
**13,918 events**. Opening that thread means ~14k events → `reduceEvents` →
thousands of `ItemView`s mounting in one frame.

### 1.2 Opening or preloading a thread downloads its entire history

`GET /api/agent-chat/sessions/{id}` returns **all** events unless `?tail=N`
is passed (`dodaios/ui/web/agent_chat_routes/threads.py:278-301`;
`store.list_events` `json.loads` every payload, `store.py:1645-1696`).

Frontend callers that fetch without a tail:

- `store/agentChat.ts` `preloadSession` (~line 1158): `fetchAgentChatSession(sessionId)`
  with no `tail`, for up to `PRELOAD_LIMIT = 2` threads at a time while the
  user sweeps the list.
- `connect(sessionId, after)` uses the websocket; with `after=0` (no cache)
  the snapshot is again the full history.
- `openSession` only resumes from cache; a cold open pays the full read.

So a single click on an old thread can move megabytes of JSON and parse
14k events before the first paint.

### 1.3 GitHub pane-status reads fail on every attempt — and retry constantly

`dodaios/agentic_ide/github_status.py` reads each visible pane's branches:
front board re-read every `_BOARD_TTL = 10 s`, background tabs warmed every
`_WARM_S = 50 s` (`read_ahead`), and a failed read retries after
`_RETRY_S = 1 s` (line ~963). Each read runs `git` subprocesses inside a
`ThreadPoolExecutor(max_workers=6)` (`_parallel`, line ~435) via
`git_overview._run` → `subprocess.run(..., capture_output=True,
creationflags=NO_WINDOW_CREATIONFLAGS)`.

Evidence in the same log:

- **1,546 ×** `Session GitHub status: reading a pane's branches failed` in
  ~4 h, each with a full traceback ending in
  `OSError: [WinError 6] Identificador inválido` from
  `_winapi.DuplicateHandle` — the Windows pipe-handle duplication
  `subprocess` performs for `capture_output`. The failure is inside the
  worker thread spawned at `github_status.py:999`.
- **18,184 ×** `POST https://api.github.com/graphql` in ~4 h
  (~75/min sustained), plus 78 × `resolving a branch's remote failed`.
- Because every read fails, `entry.failed` stays set and the 1 s retry
  keeps the churn alive indefinitely; the GraphQL budget is spent on
  answers that never arrive.

### 1.4 Log verbosity is itself a cost

`logging:callHandlers` emits every outbound `httpx` request at INFO
(`HTTP Request: POST … "HTTP/1.1 200 OK"`). The desktop log rotates at
~10 MB roughly hourly (three rotated files ≈ 30 MB for one morning), and
each line costs formatting + disk I/O inside the app process. The GitHub
failure tracebacks above add kilobytes each, 1,500+ times.

### 1.5 Baseline load worth noting (not bugs, but they add up)

- `pythonw` (backend): ~763 MB RSS, ~5,000 s CPU since boot.
- Wake-word pipeline (vosk) runs continuously: `wake-detectors-heartbeat`
  every ~10 s, `chunks` counter cumulative (not a leak — verified
  `_stat_chunks` in `vosk_kws_provider.py:521`), with periodic
  `rejected-candidate backpressure` windows.
- Telegram `getUpdates` long-poll every ~5 s (normal).
- `Ollama at http://localhost:11434 did not answer /api/tags … ConnectTimeout`
  — optional local model timing out on the profile path.
- `plugin-registry: github/atlassian connect failed: CERTIFICATE_VERIFY_FAILED`
  and `codex_core: required MCP servers failed to initialize: dodaios`
  handshake errors — retries on dead endpoints.
- `titles: the model could not write (RuntimeError)` — chat-title
  generation failing, likely retried per session.
- `agent_chat.db` = 261 MB / 108k events; `tool_result` payloads dominate
  (`list_events_of` already strips them for readers that do not need them,
  `store.py:1698`).

## 2. Problem and users

The app feels slow in three distinct ways, matching the evidence:

1. **UI freezes** when opening or scrolling long threads (renderer killed
   by the watchdog; the whole WebView reloads and the person loses place).
2. **Backend churn** burns CPU/network on work whose result is never used
   (GitHub status that always fails, full-history fetches, per-request
   INFO logging).
3. **Perceived sluggishness** from baseline load (audio pipeline, polls,
   retries on dead optional services).

Users: the owner first; every Dodaios user with long agent threads and the
Agentic IDE sidebar open. All findings are generic code paths, not
maintainer-specific setup — except where noted (Ollama, plugin SSL).

## 3. Requirements

### R1 — Bound what the timeline mounts
The thread timeline must not mount every item of a long conversation in one
frame. Acceptable shapes: windowed rendering (only items near the viewport
mount), progressive reveal in chunks, or a hard cap with a "show earlier"
control. The newest-message pin, day lines, fold groups, drag handles and
the `OPENING_TAIL` first-paint behaviour must keep working. Trace-report
telemetry must not be computed inside render for rows that are not mounted.

### R2 — Fetch transcripts incrementally
Opening a thread must not require its full history: fetch the newest N
events (the `tail` parameter already exists, cap 500) and catch up over the
existing websocket (`after=lastSeq`). `preloadSession` must use the same
bounded read. Full history stays reachable on demand (scroll-up / explicit
expand), and `reduceEvents` must handle a partial timeline honestly
(placeholders for not-yet-loaded turns, correct `lastSeq`).

### R3 — Fix the Windows git-spawn failure in pane status reads
Root-cause `OSError [WinError 6]` on `subprocess.run(capture_output=True)`
under `ThreadPoolExecutor` on Windows (candidates: concurrent pipe-handle
duplication, `NO_WINDOW_CREATIONFLAGS` interplay, CPython 3.11 bug — verify
with a minimal repro). The read path must degrade to a working mode
(serial spawns, `git_overview` batching, or a single long-lived `git` —
whichever the repro indicts) instead of failing every pane, every second.

### R4 — Stop the retry/poll storm
- Failed board reads back off exponentially (cap ≥ 60 s) instead of `_RETRY_S = 1`.
- `read_ahead` warms only tabs plausibly next (cap count, skip tabs with no
  recent activity) — or is disabled when the front board itself is failing.
- GraphQL reads batch per repository where the query allows, and the
  per-(repo, branch, credential) TTL cache is honoured across panes sharing
  a checkout (already partially done via `_slot`).

### R5 — Cut log cost
`httpx` (and equivalent per-request loggers: `httpcore`, `openai`, `anthropic`)
at WARNING or above in the desktop app; GitHub-status failures log once per
board per minute with a counter, not a traceback per pane per second.

### R6 — Event-loop and query hygiene (verify, then fix what measures hot)
- Confirm no SQLite work runs on the event loop in the session-open path
  (`list_events` is already `asyncio.to_thread`; check `mark_archived_speech`,
  `close_orphans`, catalog builds).
- `agent_chat_sessions` list queries stay indexed; check
  `list_sessions_matching` / search paths for payload scans on the 261 MB DB.
- Add a retention story for `agent_chat_events`: `tool_result` payloads are
  the bulk; propose archive-or-trim (config-gated, never silent deletion —
  see risky-actions policy) so the DB stops growing linearly with turns.

### R7 — Optional-service timeouts
Ollama profile probe and plugin connect retries get bounded timeouts and
circuit-breaking so a dead localhost:11434 or an SSL-broken endpoint does
not occupy worker threads or spam the log.

## 4. Non-goals

- Rewriting the thread store or event schema in this feature (retention is
  proposed, not mandated).
- Changing what the timeline *shows* — same content, bounded mounting.
- The always-on wake-word pipeline itself (it is a product feature; only its
  cost is noted).
- macOS/Linux parity verification beyond keeping changes platform-neutral
  (the WinError 6 fix is Windows-specific by nature; other platforms get the
  same retry/backoff improvements).

## 5. Success measures

- Opening the 13.9k-event thread produces zero `window was hung` watchdog
  events and first paint of newest messages < 1 s on the owner's machine.
- `github_status` failures drop to ~0 after R3; GraphQL calls drop > 80%.
- `jarvis_desktop.log` growth drops > 50% (dominated today by httpx INFO).
- `pythonw` steady-state CPU and the count of `UI thread STALLED` warnings
  trend down over a day of normal use.
