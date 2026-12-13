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

## Directory index follow-up

The target stays at 6.34 ms pooled client p95, 1/100 of the original
634.00 ms for the three reads. The second change starts from
`8313ecaea2`, which has the identical benchmark and handlers as
`7a402dbe32` (PR #2455). The original hashes and samples were retained.
The same Windows host, interpreter, libraries, fixture, intervals,
concurrency, nearest-rank estimator and warm-up were used again. The
machine is shared, so the repeat of the starting point is also shown.
The target comparison uses full HTTP 200 bodies, with a 404 for the
private-log control. No external model or account services are involved.

### What changes on a poll

- The app keeps one directory index per ordered set of roots, built lazily
  on a worker. It still enumerates the top level, resolves duplicate names
  in root order and reads existing markers. Counts and negative marker
  lookups can survive unchanged polls. The index never supplies file bytes.
- On local Windows volumes a one-shot subtree signal covers names,
  attributes and permissions. Root identity is checked separately. Other
  platforms verify the identities, modification times, status change times
  and modes of traversed directories. Very recent directories are rescanned
  on that path to avoid same-tick ambiguity. Failed or incomplete tracking
  falls back to fresh reads. A race during a scan triggers one retry.
- A listing is reusable only with identical archive entries and the same
  SQLite connection, total changes, data version and schema version.
  Transactions, failed enrichment and unsupported adapters bypass reuse.
  Current elapsed time is recomputed for active missions.
- Plan and artifact GETs now support private HTTP revalidation. Each
  request still resolves the path, checks access and builds the current
  representation before comparing the validator. A matching browser
  can reuse its body. The API still sends a full representation when
  file contents, steps or access change, or a fresh error when required.
  The live listing retains its full response.

### Reproduction

Run the four original commands above. On the candidate also run

```sh
python -m scripts.bench_output_api --seconds 150 --revalidate
python -m scripts.bench_output_api --seconds 150 --replay
python -m scripts.bench_output_api --browser --rounds 100
```

The optional browser leg needs Node, a resolvable `playwright-core` and its
matching Chromium headless shell. It uses a fresh browser context with
the same seven local GETs. It alternates the order of paired bursts with
`cache: "no-store"` and ordinary fetch, measuring from burst launch through
JSON parsing for each primary read. It checks equivalent content and counts
actual 304 responses on the server. This measures browser data availability,
excluding rendering, and is separate from the original HTTPX test.

### Paced client and server p95 in milliseconds

| GET or pool | n | Original | #2455 | #2455 repeat | Index | Index server | Original / index |
|---|---:|---:|---:|---:|---:|---:|---:|
| List | 50 | 669.68 | 174.26 | 144.18 | 18.20 | 12.22 | 36.80x |
| Plan | 50 | 387.37 | 25.30 | 22.45 | 22.18 | 15.10 | 17.47x |
| Artifacts | 30 | 404.28 | 30.37 | 21.07 | 24.42 | 11.06 | 16.55x |
| Chats | 30 | 423.81 | 36.55 | 25.01 | 27.73 | 12.88 | 15.29x |
| Sessions | 5 | 419.29 | 40.35 | 29.50 | 24.25 | 14.44 | 17.29x |
| Raw file | 10 | 411.77 | 24.99 | 20.54 | 18.11 | 3.99 | 22.74x |
| Private log | 10 | 418.78 | 25.38 | 20.49 | 21.53 | 2.22 | 19.45x |
| Primary | 130 | 634.00 | 152.99 | 137.63 | 21.40 | 13.40 | 29.63x |
| All | 185 | 598.86 | 149.75 | 126.12 | 23.06 | 13.40 | 25.97x |

### Seven concurrent reads

| GET or pool | n | Original | #2455 | Index | Index server | Original / index |
|---|---:|---:|---:|---:|---:|---:|
| List | 100 | 758.98 | 169.55 | 17.87 | 13.64 | 42.48x |
| Plan | 100 | 452.10 | 25.76 | 19.36 | 14.68 | 23.35x |
| Artifacts | 100 | 447.50 | 21.41 | 18.05 | 9.07 | 24.79x |
| Chats | 100 | 465.70 | 39.96 | 22.32 | 8.47 | 20.86x |
| Sessions | 100 | 452.90 | 31.15 | 19.10 | 12.36 | 23.71x |
| Raw file | 100 | 448.69 | 18.27 | 15.92 | 3.10 | 28.18x |
| Private log | 100 | 448.29 | 17.75 | 14.46 | 2.91 | 31.01x |
| Primary | 300 | 693.19 | 141.22 | 19.00 | 13.64 | 36.49x |
| All | 700 | 647.51 | 132.89 | 19.76 | 12.37 | 32.77x |

Throughput in requests per second was 10.88 originally, 46.24 after #2455 and 363.69 with the index.

### Seven concurrent reads with log growth

| GET or pool | n | Original | #2455 | Index | Index server | Original / index |
|---|---:|---:|---:|---:|---:|---:|
| List | 100 | 638.21 | 154.52 | 16.60 | 11.91 | 38.45x |
| Plan | 100 | 378.86 | 36.98 | 22.67 | 19.00 | 16.71x |
| Artifacts | 100 | 376.48 | 20.35 | 16.02 | 7.81 | 23.51x |
| Chats | 100 | 389.15 | 35.09 | 21.92 | 9.36 | 17.76x |
| Sessions | 100 | 381.93 | 30.23 | 16.73 | 10.49 | 22.83x |
| Raw file | 100 | 376.94 | 17.06 | 13.71 | 2.23 | 27.50x |
| Private log | 100 | 375.92 | 16.65 | 12.28 | 2.01 | 30.62x |
| Primary | 300 | 625.26 | 137.70 | 21.60 | 18.07 | 28.95x |
| All | 700 | 583.05 | 132.24 | 21.29 | 16.69 | 27.38x |

Throughput in requests per second was 12.61 originally, 46.22 after #2455 and 344.36 with the index.

### Repeatability and regression checks

The original 634.00 ms benchmark remains the denominator. The table uses
the first follow-up pair, in baseline-then-candidate order. The primary p95
fell from 137.63 to 21.40 ms. Individual artifact, chat and private-log p95
increased by 3.35, 2.72 and 1.04 ms in that pair. The reverse-order repeat
gave 20.34 ms with the index and 132.30 ms on the same baseline. All seven
client p95 values were lower with the index in this second pair, including
artifacts (22.56 vs 23.79), chats (26.76 vs 30.07) and the private log
(20.36 vs 20.82). No client slowdown repeated across both pairs. This
comparison does not establish a uniform speedup across the API.

All seven normalized response digests matched the original in every HTTPX
run. The two paced pairs, two transport controls, revalidation run and two
initial burst runs cover 2,695 measured requests. See the JSON output for the full
samples. The browser comparison uses a separate client and timing boundary.

### Protocol and remaining gap

During the 150-second HTTPX run, all 80 validators matched. The response
bodies for the plan and artifacts totaled 1,291,370 bytes with full GETs
and zero bytes on revalidation, excluding headers. Client p95 for the
three primary reads went from 21.40 to 20.08 ms. In Chromium 145.0.7632.6
with Node 24.19.0 and playwright-core 1.58.2 the server saw 204 revalidations
including four during warm-up. Browser p95 through JSON resolution was
19.80 ms in both modes. The bandwidth saving reproduced in the browser.
There was no measured browser latency gain from revalidation.

The first candidate run achieved 29.63x against the original baseline.
It was 15.06 ms above the 6.34 ms goal. The three primary reads still
took 8.04 and 14.73 ms pooled client p95 in two paced transport controls,
even with prebuilt response bytes and server p95 below 0.01 ms. This
demonstrates a constraint outside the route handlers on this host. It is
not a universal lower bound. Testing a new client or transport would
require another comparison, with the original series preserved. The
normal handlers also still pay for checking the archive and reading and
hashing the current worker log. Replaying a cached success without those
checks would give up freshness and permission guarantees.

The regression tests cover same-size edits with preserved timestamps,
race detection during enumeration, external edits, failed scans, access
denial, linked directories, replaced roots, concurrent reads, marker
changes, elapsed time, local and external SQLite commits and rollbacks.

### Final verification after extracting root enumeration

The final revision split root enumeration into its own helper and made
error tracking mandatory for the graph reader. Repeating the original
schedule gave 20.23 ms client p95, 13.72 ms server p95 and 31.34x versus
634.00 ms. The client gap is 13.89 ms to the 6.34 ms target. The final
full-response trials add 1,585 measurements, bringing the follow-up
to 4,280 HTTPX samples. All normalized hashes still match.

| GET or pool | Paced p95 | Paced server | Burst p95 | Growing log p95 |
|---|---:|---:|---:|---:|
| List | 18.37 | 12.88 | 23.58 | 20.84 |
| Plan | 18.73 | 14.23 | 28.54 | 28.10 |
| Artifacts | 23.12 | 11.28 | 29.20 | 21.37 |
| Chats | 27.36 | 11.07 | 36.63 | 29.10 |
| Sessions | 23.27 | 13.28 | 30.15 | 22.99 |
| Raw file | 17.90 | 2.71 | 26.76 | 20.91 |
| Private log | 21.01 | 2.97 | 24.27 | 17.26 |
| Primary | 20.23 | 13.72 | 27.70 | 27.28 |
| All | 21.63 | 13.47 | 31.68 | 27.13 |

Final throughput was 224.50 requests per second under seven-way load
and 255.96 with a growing log. Burst results varied more than the paced
trials. In the last burst, plan, artifacts, raw and private-log p95 were
higher than the first PR's burst numbers, in contrast to the earlier
follow-up burst. The paced end-to-end results for all seven reads remain
below the original and the published #2455 measurements.
