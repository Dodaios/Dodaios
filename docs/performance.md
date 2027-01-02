# Performance: the serving process stays responsive

One Python process serves the window and runs every watcher, reader and poller
under one interpreter lock. With twenty agents at work, anything that grows with
the number of agents shows up as a slow click. [ADR-0049](adr/0049-responsive-serving-process.md)
is the architecture that keeps it fast; it is the default for new code.

## Rules

1. **Cost follows change.** A tick with idle agents reads no bytes, opens no file
   and scans no directory. A busy tick reads about what the agents wrote.
   - Files that grow: keep an offset and read only appended whole lines
     (`agentic_ide/task_state.py`, `cli_title._read_claude`).
   - Files that are rewritten: gate on `(size, mtime_ns)` and expire on a slow
     clock; never cache a file changed in the last two seconds.
   - Lookups that miss: negative cache with backoff, reset when the file appears.
   - Shared files (account store, metadata caches): parse once per change.
   - In one pane refresh, branch ownership and pull requests use one worker
     response for that record. The next refresh can see new activity.
2. **The window asks once.** Per-row requests go through a batched endpoint
   (`/api/agentic-ide/git/thread-status/batch` is the pattern). While `/ws` is
   connected, views take socket events; HTTP polling is a slow fallback.
3. **Nothing blocks the event loop.** File, SQLite and subprocess work runs off the
   loop. Moving pure-Python CPU to a thread does not free the interpreter lock:
   make the work smaller first, and move what stays heavy into a worker process
   (`agentic_ide/evidence_worker.py` is the pattern). Git and GitHub work has its
   own capacity limiter.
4. **The chat store never makes a reader wait on a writer.** Reads use the pooled
   read connections in `agent_chat/session_reader.py`; filter in SQL instead of
   loading a whole history.
5. **Start-up work waits its turn.** Anything that starts after the window answers
   goes through `dodaios/core/boot_queue.py`, one item at a time.
6. **No busy waiting.** A loop that waits for a device, a file or a lock sleeps for
   most of the expected wait; a library that polls every millisecond is paced by
   its caller. Short waits and latency checks use `time.perf_counter()`:
   `time.monotonic()` ticks in 15.6 ms steps on Windows.
7. **Blocking is visible.** `core/loop_watchdog.py` logs any loop block over 100 ms
   with its stack. A new warning there is a bug. It also keeps how long ready
   requests waited: `GET /api/diagnostics/event-loop-lag`, under `recent`.

## Proof

```bash
python scripts/bench/responsiveness.py          # twenty agents, two hundred threads
python -m pytest tests/unit/perf -q             # IO budgets, run in normal CI
python -m pytest tests/unit/agentic_ide/test_busy_agents_keep_clicks_quick.py -q  # loop lag, twenty agents
```

The perf tests count opens, directory scans and bytes read, so they are
deterministic; wall-time budgets are generous. A change that makes one fail
fixes the cause, it does not raise the budget.

## Review checklist

- Does any new loop, poll or watcher do work proportional to agents, panes or
  threads when nothing changed?
- Does a new UI view poll per row, or poll while the socket is live?
- Does an `async def` call `open`, `glob`, `sqlite3`, `subprocess` or a
  whole-history query directly?
- Does new start-up work bypass the boot queue?
- Does a new loop poll a device, file or lock faster than the data can change?
- Was "faster" measured with the benchmark, before and after?

## Chat database: large tool output lives in files

`dodaios/agent_chat/blob_offload.py` keeps any tool result or tool-call string over 64 KB
out of `agent_chat.db`: the full text is a zlib file under `data/agent_chat_blobs/`
(content-addressed), and the row keeps a 4 KB preview plus a reference. Readers that
return the whole event restore it; preview-only readers (voice history, sidebar
excerpts) never open the file. A file that is gone shows the preview and a marker.
Old rows move in small paced batches on the boot queue (`LATER`), resumable from a
cursor in `agent_chat_blob_migration`. SQLite reuses the freed pages but does not shrink
the file. To give the space back, stop the app and run once:
`sqlite3 data/agent_chat.db "VACUUM;"` (needs free disk of about the database size).
Deleting a thread leaves its blob files; they are shared by content.
