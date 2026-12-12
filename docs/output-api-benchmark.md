# Output API latency

The visualization view and the node peek window use `useOutputsList`.
`OutputPreview` also fetches the selected run's plan and artifact previews.
These were the three primary reads selected before changing the handlers.
The schedule comes from `frontend/src/hooks/useOutputs.ts`, `useSessions.ts`
and `views/ChatsView.tsx` under `dodaios/ui/web`. It estimates demand from
code without collecting personal usage data.

## Reproduce

Use the same Python environment and local volume for both revisions. In a
separate worktree of baseline `6a97866716684cc0a8444d78cec0f3d79915a0e9`
copy only `scripts/bench_output_api.py` from the change. From each root run

```sh
python -m scripts.bench_output_api --rounds 100
python -m scripts.bench_output_api --seconds 150
python -m scripts.bench_output_api --rounds 100 --append
python -m scripts.bench_output_api --rounds 100 --replay
```

Each invocation creates fresh temporary databases and files. Retain the JSON
and compare `hashes` across revisions. Every measured response must have the
expected HTTP status and must match its warm reference after canonical JSON
serialization. The one live duration is checked for non-negativity and then
excluded from the digest. The other fields, ordering and file timestamps are
deterministic. Use Python with assertions enabled.

- One Uvicorn server thread on loopback with h11, the production output,
  session and chat routers on an isolated FastAPI app, and one async HTTPX
  client in the same process. No desktop bootstrap, global middleware, live
  accounts, remote network or model time. The chat titler uses local rules.
- 160 missions, four text deliverables each, one active run with 1,200
  workspace files, 8,000 progress frames and 160 correlated tool calls.
  The control routes read 100 voice sessions and 100 text threads, fetch
  a deliverable and check that a private log returns 404.
- Three warm-up bursts. Each load round starts seven concurrent GETs and
  waits for all bodies. The paced run starts list and plan every 3 s, files
  and chats every 5 s, and sessions every 30 s. It adds a raw read and a
  denied read every 15 s as synthetic controls. Views overlap deliberately.
  With only five session samples the paced p95 there is the maximum.
- `--append` adds a progress frame before each plan poll. Changed results,
  replacement at equal size and time, and deletion are covered by unit tests.
  `--replay` serves recorded bytes in the benchmark alone to measure the
  transport and scheduling overhead. It is excluded from all speedups.
- The client clock spans request start through body receipt. Server time
  spans ASGI entry to response start, including routing and serialization.
  Nearest-rank p95 is computed separately over individual samples, including
  the two pooled rows. Subtracting these percentiles would not measure network
  time. Throughput includes the slowest route in each round.

## Measurements

Windows 11 build 26200, Python 3.12.12, SQLite 3.50.4, FastAPI 0.138.0,
Uvicorn 0.49.0 and HTTPX 0.28.1. Each table reports milliseconds.
All seven normalized response hashes matched between revisions.

### Seven concurrent reads

Throughput rose from 10.88 to 46.24 requests per second.

| GET or pool | n | Client before | Client after | Speedup | Server before | Server after |
|---|---:|---:|---:|---:|---:|---:|
| /api/outputs | 100 | 758.98 | 169.55 | 4.48x | 754.90 | 166.65 |
| /{slug}/plan | 100 | 452.10 | 25.76 | 17.55x | 426.66 | 20.61 |
| /{slug}/artifacts | 100 | 447.50 | 21.41 | 20.90x | 414.43 | 11.47 |
| /api/chats | 100 | 465.70 | 39.96 | 11.65x | 17.80 | 23.55 |
| /api/sessions?limit=100 | 100 | 452.90 | 31.15 | 14.54x | 429.08 | 23.72 |
| File content | 100 | 448.69 | 18.27 | 24.56x | 3.56 | 3.39 |
| Hidden log (404) | 100 | 448.29 | 17.75 | 25.25x | 3.63 | 2.95 |
| Three primary reads | 300 | 693.19 | 141.22 | 4.91x | 689.52 | 137.78 |
| All reads | 700 | 647.51 | 132.89 | 4.87x | 642.62 | 129.51 |

### Polling schedule over 150 seconds

| GET or pool | n | Client before | Client after | Speedup | Server before | Server after |
|---|---:|---:|---:|---:|---:|---:|
| /api/outputs | 50 | 669.68 | 174.26 | 3.84x | 659.57 | 162.06 |
| /{slug}/plan | 50 | 387.37 | 25.30 | 15.31x | 356.95 | 17.02 |
| /{slug}/artifacts | 30 | 404.28 | 30.37 | 13.31x | 350.62 | 10.77 |
| /api/chats | 30 | 423.81 | 36.55 | 11.60x | 14.82 | 15.04 |
| /api/sessions?limit=100 | 5 | 419.29 | 40.35 | 10.39x | 392.77 | 19.89 |
| File content | 10 | 411.77 | 24.99 | 16.48x | 4.74 | 4.01 |
| Hidden log (404) | 10 | 418.78 | 25.38 | 16.50x | 4.24 | 3.41 |
| Three primary reads | 130 | 634.00 | 152.99 | 4.14x | 630.25 | 149.65 |
| All reads | 185 | 598.86 | 149.75 | 4.00x | 595.26 | 147.13 |

### Seven concurrent reads with an advancing log

Throughput rose from 12.61 to 46.22 requests per second.

| GET or pool | n | Client before | Client after | Speedup | Server before | Server after |
|---|---:|---:|---:|---:|---:|---:|
| /api/outputs | 100 | 638.21 | 154.52 | 4.13x | 633.87 | 150.72 |
| /{slug}/plan | 100 | 378.86 | 36.98 | 10.24x | 355.52 | 31.87 |
| /{slug}/artifacts | 100 | 376.48 | 20.35 | 18.50x | 347.69 | 12.14 |
| /api/chats | 100 | 389.15 | 35.09 | 11.09x | 12.30 | 20.09 |
| /api/sessions?limit=100 | 100 | 381.93 | 30.23 | 12.63x | 359.38 | 22.82 |
| File content | 100 | 376.94 | 17.06 | 22.09x | 2.65 | 2.93 |
| Hidden log (404) | 100 | 375.92 | 16.65 | 22.58x | 2.58 | 2.26 |
| Three primary reads | 300 | 625.26 | 137.70 | 4.54x | 621.18 | 134.31 |
| All reads | 700 | 583.05 | 132.24 | 4.41x | 579.43 | 128.06 |

## Interpretation

All client p95 values fell. Internal chat p95 rose from 17.80 to 23.55 ms
in the concurrent run and from 14.82 to 15.04 ms on the polling schedule.
Several controls can now execute concurrently with the archive scan.
These measurements include scheduling on a shared machine and do not
establish an isolated speedup for unchanged handlers.

The list made 321 SQL statements for 160 runs. Batching reduced that to
five, retaining the per-mission 50-event window. A separate local profile
measured 25–40 ms just to enumerate 160 known leaf directories, even without
finding the tasks or checking the database. The list still checks the disk
on every request to reflect external edits and deletes. The file reader
prunes workspace and scratch subtrees and skips links to avoid exposing
a preview outside the archive. The deletion check retains its original walk.

A bounded per-app plan cache verifies the bytes before reuse. Unchanged
prefixes followed only by complete progress frames retain their steps.
New actions, results and ambiguous changes go through the full parser.
These warm measurements do not predict cold reads or constant new actions.

The 100-fold primary target remains open. Even replaying the response bodies
without route work measured 7.54 ms pooled p95 under burst load against a
6.93 ms target. The measured replay values for list, plan and files were
5.09, 5.22 and 8.01 ms. This control is specific to this machine and client.
Closing the gap would require an authoritative index that observes out-of-band
file changes and lower client and transport overhead, for example coalescing
polls. A time-based cache would trade freshness for speed. The measurements
cover these seven reads only.
