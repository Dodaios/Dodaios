---
status: Draft
owner: "GVRO"
reviewers: ["Tech Lead"]
updated_at: "2026-12-13"
feature_size: "L"
---

# Tasks — app-responsiveness

Ordered by risk-adjusted value. Each task lists its spec requirement and
how it is verified. PRs land through `scripts/agent_land.py` from a
worktree off `origin/main` (AGENTS.md).

## Phase 1 — stop the bleeding (small, independent)

- [x] **T1. Demote chatty loggers** (R5)
  `httpx`, `httpcore`, `openai`, `anthropic` (and `telegram`/`telegram.ext`
  if they log per-poll) to WARNING in the desktop process unless a debug
  env/flag is set. Verify: boot the app, tail `data/jarvis_desktop.log` for
  10 min — no `HTTP Request:` INFO lines; normal app logs still appear.

- [x] **T2. Backoff instead of 1 s retry** (R4, partial)
  `_Board` gains `failures: int`; `_board_pause` returns
  `min(60, 2 ** min(failures, 6))` after a failed read, reset on success.
  Also skip `_read` entirely while in backoff. Verify: unit test + the
  `pane-github-status` thread idles during an injected failure.

- [x] **T3. One-line-per-board failure logging** (R5)
  `_tolerant` (and the board-level equivalent) logs the first traceback,
  then counts; a single WARNING per board per minute carries the count.
  Verify: induce a failure, confirm ≤ 1 traceback + periodic counts.

## Phase 2 — root-cause the Windows spawn failure

- [ ] **T4. Minimal repro of WinError 6** (R3) — *not done: the spawns got `stdin=DEVNULL` (PR #44) as the likely cause; the standalone repro was never run*
  Script/spike: `ThreadPoolExecutor(6)` looping
  `subprocess.run(["git","--version"], capture_output=True,
  creationflags=NO_WINDOW_CREATIONFLAGS)` for ~60 s inside the app venv.
  Record whether it reproduces standalone vs only in-process. Output goes
  in the PR description — it decides the fix shape.

- [~] **T5. Fix the spawn path** (R3) — *mitigated in PR #44, unverified on the owner's machine*
  Per the repro: serialise `_run` (semaphore) or move pane reads to one
  worker; keep `_PARALLEL_READS` only if it stays correct. Verify: the
  repro script clean for 5 min; `github_status` reads return real data on
  the owner's machine (pane headers show PR state again).

## Phase 3 — bounded transcripts

- [x] **T6. Backend: expose `before_seq` on the session route** (R2)
  `GET /sessions/{id}` accepts `tail` + `before_seq` (map to
  `list_events(through_seq=…)`); response marks `has_older`. Route tests.

- [x] **T7. Frontend: partial timeline + "load earlier"** (R2)
  `reduceEvents`/`EMPTY_TIMELINE` gains `hasOlder`/`oldestSeq`; timeline
  renders a "Show earlier messages" row at top that fetches the previous
  chunk and prepends; `preloadSession` and cold `openSession` use
  `tail=200`-ish instead of full history; ws `after=` resume unchanged.
  Verify: vitest for prepend/lastSeq correctness; open the 13.9k-event
  thread — first paint fast, scroll-up loads older chunks.

## Phase 4 — bounded mounting

- [x] **T8. Window the timeline** (R1)
  Implement the chosen shape from sad.md §R1 (manual windowing preferred).
  Move per-row `useMemo` work (plan views, stretch joins, telemetry) so it
  runs for mounted rows only. Verify: jsdom test mounts bounded nodes for
  a 2k-item timeline; scroll/anchor/dock-to-bottom behaviours unchanged;
  zero `window was hung` watchdog events over a day of use.

## Phase 5 — hygiene (proposal first)

- [x] **T9. Retention** (R6) — [ADR-0048](../../adr/0048-chat-tool-output-retention.md).
  The owner approved implementing it; it stays opt-in
  (`[memory] chat_tool_output_retention_days`, default 0) because it mutates
  stored history. `dodaios/agent_chat/retention.py`.

- [x] **T10. Dead-service circuit breakers** (R6b)
  Ollama: a server that does not answer (transport error) is not probed or
  warmed again for 5 min (`ollama_profiles._down_since`). Plugins: the registry
  already retries with exponential backoff (`_retry_connection`), so nothing to add.

## Verification (feature-level)

- `python scripts/ci/run_tests_parallel.py` on touched files +
  `cd dodaios/ui/web/frontend && npm run build` before landing.
- Acceptance = spec.md "Success measures", re-measured on the owner's
  machine after merge: no watchdog hangs on long threads, GraphQL calls
  down > 80%, log growth down > 50%.
