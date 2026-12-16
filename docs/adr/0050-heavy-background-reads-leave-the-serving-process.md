# ADR-0050: Heavy background reads leave the serving process

- **Status:** Accepted
- **Date:** 2026-12-16

## Context

The backend serves every click, WebSocket frame and route on one asyncio loop
(`DesktopApp._run_backend`, `dodaios.ui.web.launcher`). Many background jobs run
in threads of the same process. Python lets one thread at a time run Python
code. A background thread that runs pure Python gives the loop the interpreter
back only in short slices, and with several such threads the loop waits its
turn behind all of them. The loop never stops, so the stall watchdog
(`dodaios.core.loop_watchdog`, 15 s) stays silent while every click is late.

On 2026-12-16 the app froze while about twenty coding agents worked. A
sampling profile of the live backend put 80 % of the samples that held the
interpreter in one thread, `pane-github-status`: the pull request status
reader took every shell command of every growing thread record apart again
with `shlex` and resolved its folders again. PR #2585 added a parse memo per
record. It removed the worst cost, but it did not remove the problem: the
reader still walks every record from its first event on each read, in this
process.

### Measured

All numbers come from this machine (Windows 11, Python 3.11, other agents
running), with the harness of
`tests/unit/agentic_ide/test_busy_agents_keep_clicks_quick.py`: twenty
threads with 1,500 recorded shell calls each, each growing by three calls a
second, each thread's status board asked for every second the way the route
asks for it, records read again after 2 s instead of 15 s to compress time.
"Lag" is how long a ready callback waits on the loop (the new
`dodaios.core.loop_lag` probe); a "click" is a ready request plus a small
JSON answer.

| Variant | Loop lag p95 | Loop lag max | Click p95 | Boards read again in 12 s |
|---|---|---|---|---|
| Evidence read here, with the PR #2585 memo | 338 ms | 1,713 ms | 357 ms | 20 of 20 |
| Evidence read here, without the memo | 4 ms | 89 ms | 3 ms | **0 of 20** |
| Evidence read in the worker (this ADR) | 18 ms | 37 ms | 19 ms | 20 of 20 |

Without the memo the loop looks quiet on Windows because most of each read is
folder resolution, which waits on the file system without holding the
interpreter. The reads then never finish: no board was brought up to date in
the measured window, so the guard test fails on its freshness check instead
of its latency check. On the user's machine the same reads held the
interpreter in `shlex` (the 80 % profile), and both failures showed at once.

The other jobs in the serving process, each run in a loop in one background
thread for six seconds while the probe measured the loop:

| Job | Where it runs | Cost per call | Loop lag p95 / max while it runs | When |
|---|---|---|---|---|
| Status evidence, one 1,500-call thread read again (`session_branches._read_from` via `github_status.statuses`) | `pane-github-status`, `pane-github-ahead` threads | 0.57 s CPU warm, 2.1 s cold | see table above | every grown record, every 15 s per thread |
| Session folder lookup, one miss (`agent_transcript._codex_file`, a recursive glob over 276 session files) | any caller of `agent_transcript.stamp` / `read_timeline` | 51 ms CPU | 0.4 / 0.9 ms | every evidence read and every timeline poll |
| The same lookup for twenty agents (`stamp` ×20) | same | 1.3 s CPU | 0.6 / 497 ms | per round of board reads |
| Copy of a kept transcript log, 12,000 events (`transcript_rows._log_copy`, a deep copy) | every `read_timeline` of a kept record | 72 ms CPU | 48 / 78 ms | every timeline poll and evidence read |
| Secret scan of a 2 MB file (`handoff_workspace.sensitive`) | handoff routes, worker thread | 658 ms CPU | 221 / 617 ms | per file, on a handoff |
| Whole snapshot of this checkout (`handoff_workspace.collect`) | handoff routes, worker thread | 5.8 s wall, 2.1 s CPU | 0.4 / 1,560 ms | on a handoff |
| Wake-word scoring of one second of audio (`dodaios_provider.Detector.feed`) | `asyncio.to_thread` per audio chunk | 11 ms CPU | 0.4 / 1.4 ms | continuously while listening |
| Voice-call marks on a lead record of 18,300 events (`archived_speech.mark_archived_speech`) | `asyncio.to_thread` in the thread routes | 122 ms CPU | 46 / 72 ms | each time the lead conversation opens |

Wake-word scoring spends its time in NumPy, which releases the interpreter,
so it does not hurt the loop. Regular-expression scans and deep copies hold
the interpreter for their whole call; those are the spikes.

### Relation to ADR-0049

ADR-0049 (merged the same day) makes background work scale with change:
reading by offset, asking once per window instead of once per row, and an
empty boot path. This ADR covers what is left once the work is small but
still runs on the serving process's interpreter: measuring that, guarding it
in CI, and moving the CPU-heavy reads into a worker process. Both apply.

## Decision

1. **Measure the loop all the time.** `dodaios.core.loop_lag.LoopLagProbe`
   runs in every serving process (desktop, headless, browser), started by
   the WebServer startup beside its other background helpers. Twice a second it
   asks the loop to run a callback from another thread and keeps how long the
   callback waited. The last two minutes give p50, p95 and maximum;
   `GET /api/diagnostics/event-loop-lag` returns them under `recent`, and a p95
   above 100 ms is logged as `Event loop is SLOW` at most every five minutes.
   A probe that has not run yet counts with its age, so a stopped loop shows
   growing lag instead of no samples.

2. **Guard it in CI.** `test_clicks_stay_quick_while_twenty_agents_work` runs
   the load above against the real status reader and the real worker, with no
   network and no provider, and fails when loop lag or click time exceeds
   100 ms at p95, or when fewer than half the boards were read again. A second
   test, marked `slow` and not run in CI, runs the same load with the evidence
   read in this process and expects it to miss the budget
   (`pytest -m slow -k reading_here`).

3. **CPU-heavy reads run in a worker process; the serving process waits for
   small answers.** A worker follows the pattern of the PTY host and the turn
   host: started from this process with `python -m <module>`, or with a private
   flag routed by `dodaios/__main__.py` in a frozen build. It differs in one
   point on purpose: it lives exactly as long as the app. It talks over its
   standard input and output and ends when its input closes, so it needs no
   state file, port or token, and nothing has to survive a restart. A thread
   that waits on a pipe holds no interpreter lock, so the loop keeps running.
   When the worker cannot answer (it will not start, it died, it took longer
   than two minutes, or it reported an error), the read happens in this
   process as before: a slow answer is better than a wrong or missing one.

4. **The first move is the status evidence reader.** It is the measured
   cause of the 2026-12-16 freeze and the largest steady cost.
   `session_branches._evidence` asks `session_branches.offload`, set by
   `dodaios.agentic_ide.evidence_worker_client.enable()`; the worker
   (`dodaios.agentic_ide.evidence_worker`) runs the unchanged
   `session_branches.local_evidence` with its caches and the PR #2585 memo,
   and returns the small `_Found` record. The CLI transcripts, sub-agent
   records and folder lookups are read in the worker. Git and GitHub calls stay
   where they are: they wait on processes and sockets and hold no lock. The
   WebServer startup (desktop, headless and direct starts alike) enables the
   worker from a pool thread after the app is published; the process itself
   starts on the first status read, in a background thread. Nothing is added to
   the boot path.

5. **Records that only grow are sent and read by what is new.** A thread's
   own record lives in the chat store, which the worker does not open. The app
   keeps, per thread, the last stored sequence number it sent; each request
   reads only the rows after it (`store.list_events(after_seq=...)`, exposed as
   `PaneBranchRecord.events_after`) and sends only tool calls and results. The
   worker appends them; a `conversation_cleared` row drops what came before, as
   `list_events` does. A request whose cursor does not match the worker's is
   answered with `resend`, and the app sends the whole record once. The worker
   forgets a thread after 30 idle minutes. The serving process therefore pays
   for a grown record by its new rows only.

## Next moves, in order of measured cost

These follow the same decision and are not part of this change:

1. **Parse only new lines, in the worker too.** The worker still walks every
   event of a record on each read (0.57 s CPU per warm read of a 1,500-call
   record), off the serving process but on a CPU core. `session_calls` and
   `session_pull_requests` should fold each new event into the previous
   `_Found` instead. `tool_runs` pairs a call with a result that may arrive in
   the next chunk, so the fold keeps its open calls as state.
   `transcript_resume.Resumer` already does this for the two largest
   transcript formats: it keeps the byte offset and parser state per record and
   checks the bytes before the offset to notice a rewritten file.

2. **Stop copying kept transcript logs.** `transcript_rows._log_copy` deep-copies
   the whole kept log on every read (72 ms for 12,000 events, holding the
   interpreter). A read that only needs the events can take a shallow copy of
   the list, or the evidence reader can take the events without the log. The
   resumer keeps only 24 records; with twenty agents and their timelines the
   kept set thrashes and records are read from their first line again.

3. **Find a session's file once.** `agent_transcript._codex_file` globs every
   session folder for each call (51 ms per miss with 276 files, 1.3 s for
   twenty agents per round). A path found once does not move, so a map from
   session id to path, filled by one scan and refreshed on a miss at most once
   a minute, removes this cost.

4. **Handoff snapshots go to the worker pattern.** The secret scan and file
   reads of `handoff_workspace.collect` hold the interpreter for up to 1.5 s.
   They run on a person's click, so they are rare, but each one freezes every
   other click for that long.

5. **Voice-call marks read the tail only.** `mark_archived_speech` runs over
   the events of the lead conversation each time it opens (122 ms for 18,300
   events). It needs only the voice turns, so it can read them by kind, or keep
   its answer per sequence number.

Wake-word scoring stays in-process: NumPy releases the interpreter, and its
loop impact measured at 0.4 ms p95.

## Consequences

- With twenty busy agents the loop's p95 lag drops from 338 ms to 18 ms on the
  same machine. The status work still costs CPU, in another process; next
  move 1 removes most of it.
- One more process while the app runs, started only when a status read
  happens. It holds the tool calls of the threads read in the last 30 minutes
  (about 3.5 MB per 1,500-call thread in the harness). Its log is
  `logs/evidence_worker.log` in the app data folder.
- The worker reads with the same code and caches as the app did, so its
  answers are the same; a record is re-read at most every 15 s there as here.
- A failure of the worker degrades to the old in-process read and is logged,
  never to a missing status.
- Works the same on Windows, macOS and Linux: a child process with pipes,
  `NO_WINDOW_CREATIONFLAGS` on Windows, a private flag in frozen builds.
