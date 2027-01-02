---
status: Draft
owner: "GVRO"
reviewers: ["Tech Lead"]
updated_at: "2026-12-13"
feature_size: "L"
---

# SAD — app-responsiveness

## 1. Where each requirement lands

### R1 — Bound timeline mounting (`ThreadTimeline.tsx` + store)

The render tree today is `shown.map(item => <ItemView>)` over the whole
`timeline.items` array. Two candidate shapes:

- **Manual windowing (preferred).** The scroller already tracks
  `scrollTop`/`scrollHeight` for the pinned-to-bottom behaviour. Render only
  items intersecting `[scrollTop - overscan, scrollTop + viewport +
  overscan]` with spacer `div`s of measured/estimated height above and
  below. Variable-height rows make pure index math wrong; the cheap version
  keeps per-item heights in a `Map` filled as items mount/unmount and
  re-estimates on resize. This is the same pattern chat apps use; no new
  dependency.
- **Chunked reveal (fallback).** Mount the newest K items, append older
  chunks on scroll-up ("Show earlier messages"). Simpler, keeps DOM small,
  but changes scroll anchoring semantics and the day-line/fold layout.

Either way: `usePlanViews`, `joinStretches`, `foldFinished` and the
`trace_report` builders must run **per mounted row**, not per conversation
item — today several `useMemo`s in `ThreadTurn` recompute over `turn.blocks`
for every turn on every timeline change, which is the O(n²) smell behind the
watchdog stacks (`Ed`/`Zde`/`ot(...)` frames).

The `OPENING_TAIL` first-paint path stays: it already shows the newest slice
first; windowing makes the rest cheap instead of deferred-but-complete.

### R2 — Incremental transcript fetch (`agentChat.ts`, `agentChatApi.ts`, ws route)

The protocol already supports it: `GET /sessions/{id}?tail=N` (N ≤ 500) and
`GET /sessions/{id}/ws?after=<seq>` resume. What is missing is a *partial
timeline* model:

- `reduceEvents(EMPTY_TIMELINE, tailEvents)` must mark the timeline as
  "truncated at seq S" (`hasOlder`), and `connect(sessionId, lastSeq)`
  continues live from there — already how `openSession` resumes from cache.
- Scroll-up (or an explicit "load earlier" row) fetches
  `/sessions/{id}?tail=N&before_seq=S`… the route has `after_seq`/
  `through_seq` internally but the public `tail` param only reads the
  newest N; add `before_seq` (or reuse `through_seq`) so older chunks can be
  prepended. Check `list_events` signature — it already takes
  `through_seq`; expose it.
- `preloadSession` switches to `tail` (e.g. 200) — a hover-preview does not
  need 14k events.
- `mark_archived_speech` (jarvis surface) must run per fetched chunk, not
  assume the full list.

Alternative considered — server-side pagination of the whole timeline —
rejected: the websocket already streams deltas; only the *initial snapshot*
needs bounding, and `tail`+`after` covers it.

### R3 — WinError 6 on Windows git spawns (`git_overview._run`, `github_status._parallel`)

`subprocess.run(capture_output=True)` duplicates pipe handles into the child
on Windows; `DuplicateHandle` failing with `WinError 6` under a 6-thread
pool smells like the known CPython 3.11 race where a `Popen` object's
internal handle is closed by a concurrent `_cleanup`/`__del__`, or handle
exhaustion. Reproduce minimally first (spawn `git --version` in a
ThreadPoolExecutor loop from the app's venv) before picking the fix:

- If it reproduces standalone → likely a CPython bug; mitigation is to
  serialise spawns (a module-level `threading.Semaphore(1)` around
  `_run`) or move pane reads onto one dedicated worker thread.
- If it only reproduces inside the app → suspect handle pressure from the
  WebView2/pythonw mix; same serialisation fix applies, plus auditing for
  leaked `Popen` handles (`_run` already `subprocess.run`s, which waits).

The `_tolerant` wrapper must also stop emitting a traceback per pane per
retry — see R5.

### R4 — Poll/backoff (`github_status.py` constants + callers)

- `_RETRY_S = 1` → exponential per board: `min(60, 2**failures)` stored on
  `_Board`; reset on success.
- `_WARM_S = 50` read-ahead: keep, but skip boards whose front read is
  failing (`entry.failed`) and cap `_ahead` size.
- GraphQL: `_snapshot` TTLs (`_LIVE_TTL=20`, `_SETTLED_TTL=300`) are per
  (repo, branch, credential) — good. The remaining multiplier is *panes ×
  branches × repos*; `MAX_PANE_BRANCHES` already caps per-pane branches.
  Add: when `entry.failed`, do not start `_read` at all until backoff
  expires (today `_board_pause` returns `_RETRY_S` and `_read` still runs
  git for every pane before any GraphQL call — the git storm is the real
  cost, GraphQL second).

### R5 — Logging (`desktop_boot` / logging setup)

Find where the root/std handlers are configured for the desktop process
(`dodaios/ui/desktop_boot.py`, `logging:callHandlers` is the stdlib
`HTTPConnection`/`httpx` logger path). Set `logging.getLogger("httpx").setLevel(WARNING)`
(+ `httpcore`, `openai`, `anthropic`, `telegram` if present) unless a debug
flag is on. For `github_status`, replace per-item `logger.opt(exception=True)`
inside `_tolerant` with a per-board summary: first failure logs the
traceback, subsequent identical failures increment a counter logged once a
minute.

### R6 — Store/query hygiene

- `list_events` is already called via `asyncio.to_thread` on the session
  route — verify the ws snapshot path does the same (check the `/ws`
  handler in `agent_chat_routes`).
- `list_sessions` uses `idx_agent_chat_sessions_updated` — fine at 83 rows.
  `list_sessions_matching` and `/sessions/search` scan `payload` text —
  acceptable now, note in code if it grows.
- Retention: propose `agent_chat_events` archival — e.g. `tool_result`
  payloads older than N days replaced by a stub `{truncated: true,
  bytes: n}` via a maintenance task, config-gated
  (`agent_chat.retention_days`, default off in v1). This is the only item
  touching stored data; it needs the risky-actions review and a migration
  note, not a silent delete.

### R6b — Dead-service timeouts

- Ollama profile probe: the `ConnectTimeout` path should cache the failure
  for a few minutes instead of re-probing per request.
- `plugin-registry` connect failures (SSL): exponential backoff per plugin,
  log once.

## 2. Ordering and risk

| Phase | Items | Risk |
|---|---|---|
| 1 | R5 logging, R4 backoff constants | Low — constants + logger levels |
| 2 | R3 WinError 6 repro + fix | Medium — needs the minimal repro first |
| 3 | R2 tail fetch + `before_seq` + partial timeline | Medium — protocol-visible change, frontend+backend |
| 4 | R1 windowing | Medium-high — scroll/anchor correctness, the visible win |
| 5 | R6 retention proposal (design only → separate feature if approved) | High — data mutation, needs owner sign-off |

Phases 1–2 are independent quick wins and should land first; 3 and 4 are
the real fix for the hangs and can be one PR or two (backend protocol, then
frontend windowing).

## 3. Test plan hooks

- R3: a unit test that hammers `_run`/`_parallel` and asserts no
  `WinError 6` (or documents the serialisation); a test that a failing
  board does not retry within the backoff window.
- R4: existing `github_status` tests + a new backoff test.
- R2: route test for `before_seq`; store test for `tail`+prepend;
  frontend test that `preloadSession` sends `tail`.
- R1: jsdom test that a 2k-item timeline mounts bounded DOM nodes and
  scroll-up reveals older items; watchdog regression = the acceptance
  measure in spec.md.
