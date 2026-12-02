# Coding-agent worker cost

The controlled experiment refuted the idle-load hypothesis for coding threads.
CPU and memory stayed below both per-session thresholds, and idle CPU was at most
1.15% of busy CPU at the same positive session count, using the two-run means.
The first thread started a shared turn host that accounted for much of the
63.1 MB increase. Opening five more threads added only 1.2 MB in total.

## Results

Each row averages two 60-second windows. Helpers and workers include the turn
host, fake worker processes, Python launchers and Windows console helpers.

| Sessions | State | Dodaios CPU s | Dodaios RSS MB | Helpers and workers CPU s | Helpers and workers RSS MB | Tree CPU % | Tree RSS MB |
| ---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | Idle | 0.000 | 65.2 | 0.000 | 12.4 | 0.000 | 77.6 |
| 0 | Active baseline | 0.000 | 65.2 | 0.000 | 12.4 | 0.000 | 77.6 |
| 1 | Idle | 0.023 | 81.5 | 0.000 | 59.2 | 0.039 | 140.7 |
| 1 | Active | 1.758 | 81.9 | 0.289 | 81.0 | 3.411 | 163.0 |
| 3 | Idle | 0.000 | 81.8 | 0.000 | 59.5 | 0.000 | 141.4 |
| 3 | Active | 4.867 | 82.5 | 0.562 | 125.0 | 9.049 | 207.6 |
| 6 | Idle | 0.031 | 81.8 | 0.000 | 60.1 | 0.052 | 141.9 |
| 6 | Active | 9.719 | 83.4 | 1.242 | 190.9 | 18.266 | 274.4 |

| Open sessions | Extra idle CPU percentage points per session | Extra idle RSS MB per session |
| ---: | ---: | ---: |
| 1 | 0.039 | 63.07 |
| 3 | 0.000 | 21.25 |
| 6 | 0.009 | 10.71 |

Per-session values subtract the zero-session baseline before dividing by the
session count. The first open thread accounted for nearly all the increase in
idle RSS. Both repetitions found zero fake workers during idle and the full
requested worker count throughout each active window. The
[per-process CSV](agent-worker-benchmark-data.csv) includes both repetitions.

At idle, only the Dodaios backend accumulated measurable CPU. The shared turn
host retained about 32 MB of RSS with no measurable CPU increment. The source
shows that `TurnHost._idle_watch` wakes every five seconds and that the
seat-switch task can wake the backend every eight seconds. Process counters
give no timing breakdown within the backend. At six active sessions the
backend used 89% of the tree's CPU time. The shared turn host used 0.953 CPU s
and the six fake workers together used 0.289 CPU s.

## Running machine

Two additional read-only samples of the running machine classified processes
by executable, launcher marker and ancestry. The samples used CPU deltas and
the mean of the start and end RSS for processes visible at both endpoints.
Windows system idle time was excluded. Normal activity continued throughout.

| Process family | CPU % in the two samples | RSS MB in the two samples |
| :--- | :--- | :--- |
| Dodaios agent hosts and descendants | 15.64, 80.97 | 4,944, 6,299 |
| Dodaios desktop/backend and other descendants | 286.66, 257.44 | 4,161, 4,253 |
| Independent browsers and WebViews | 26.48, 20.56 | 3,853, 3,440 |
| Detected local model runtime | 0.00, 0.00 | 16, 16 |
| Other accessible processes | 867.33, 544.22 | 12,487, 11,767 |

The agent-host family accounted for 1.3% and 9.0% of observed CPU. Large
individual contributors included `MsMpEng.exe`, `SearchIndexer.exe` and the
desktop's `msedgewebview2.exe` instances. The real agent trees also held
4.9–6.3 GB of summed RSS and included ongoing work. These live snapshots
mix active and idle sessions, and process families can contain tools the
agents started. They cannot establish the idle cost of a real runner, nor
the cost of an external model server. The evidence supports keeping the
current worker lifecycle.

## Method

The control used runtime revision `1b7eea83c0d5` on Windows with a Ryzen 7 7800X3D
(16 logical processors) and Python 3.12.12. Both repetitions used the same runtime.

For each of 0, 1, 3 and 6 sessions, the runner starts a fresh, isolated process
with the production `AgentChatService`, CLI pipeline, turn host and SQLite store.
It completes one no-op per session, settles for two seconds and measures 60 seconds
with the threads open. Then it starts a no-op on every thread. Each fake emits
about ten stream messages per second. The active window starts after every turn
has emitted output and includes 60 seconds of concurrent processing. The first
repetition goes from 0 to 6 sessions and the second goes from 6 to 0.

The sampler runs outside the process tree. CPU time is the change in each process's
own user plus system time. A CPU reading of 100% is one logical core. RSS is the
time-weighted working set in decimal MB, with 39 to 59 snapshots per window.
Sums of RSS count shared pages in each process that maps them. The 0-session
active window is a repeat baseline with no turns to run. The measured Dodaios process is the
coding-thread backend. The desktop, WebView and terminal grid have their own
processes and lifecycle.

The launch substitution uses a standard-library fake with zero model tokens.
The benchmark runs with a disposable home and data directory. It records process
names, roles, PIDs, parent PIDs, CPU time and RSS in the JSON output.

```bash
python scripts/measure_agent_workers.py --output agent-worker-measurements.json
```
