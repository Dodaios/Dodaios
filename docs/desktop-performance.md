# Desktop start and responsiveness

How fast the desktop app starts and answers a click, how to measure it, what the
measurements of 2026-12-15 found, what was changed and what is still open. The
earlier work on the voice path is in `docs/diagnostics/BOOT-TTU-NOTES.md`.

## Measuring

```bash
python scripts/bench/seed_desktop_profile.py <root>          # once: a synthetic profile
node scripts/bench/desktop_start.cjs --profile <root>        # five warm starts, medians
node scripts/bench/desktop_start.cjs --profile <root> --mode cold --cpu 4
node scripts/bench/desktop_start.cjs --profile <root> --repo <other checkout>   # A/B
```

`desktop_start.cjs` starts the desktop backend path without a window, waits
`--shell-delay` ms in place of the window's own start, and opens the app in
headless Chromium. It never touches a running app: own data folder, own port,
own home folder, voice off. It reports, in milliseconds from process start:

| Mark | Meaning |
|---|---|
| `serving` | the port answers; the window could be created |
| `interactive` | the real app answers requests |
| `firstPaint` | first contentful paint of the page (the start screen) |
| `appMounted` | the start screen is gone and the app has rendered |
| `composer` | the conversation's input box is in the page |
| `burstEnd` | the last first-time API read of the first ten seconds was answered |
| `apiP50`, `apiP90`, `apiMax` | how long those reads took |
| `longTasks` | main-thread time in tasks over 50 ms during the first 15 s |
| `domNodes` | elements in the page after those 15 s |

An empty profile hides most of the cost. The seeded one used for the numbers
below had 200 coding threads in five git repositories (63,742 events) and one
assistant conversation of 150 turns. The script now makes 460 threads unless
told otherwise (`--threads`, `--lead-turns`).

Headless Chromium on Linux is not the desktop window on a person's machine.
Compare runs of the benchmark with each other, on one machine, and take what
the app itself records for the real thing: every start writes one row to
`<data>/state/startup_times.jsonl` (`serving`, `window_painted`, `interactive`,
`services`), and a frozen window or a blocked serving loop is written to the
desktop log.

## Targets

There is no public ranking of desktop apps by speed. These are the published
thresholds the app is held against:

| Measure | Good | Source |
|---|---|---|
| Response to a click or key | 100 ms feels instant, 1 s keeps the flow | response-time limits (Nielsen) |
| Interaction to next paint, 75th percentile | 200 ms or less | Core Web Vitals |
| Largest contentful paint | 2.5 s or less | Core Web Vitals |
| Layout shift | 0.1 or less | Core Web Vitals |
| A task on the main thread | 50 ms or less | RAIL, long animation frames |
| A frame | 16.7 ms | 60 frames a second |
| First frame after launch | about 400 ms | platform launch guidance |

A score of 100 in a page audit's desktop preset needs roughly: first
contentful paint 0.55 s, largest contentful paint 0.6 s, total blocking time
65 ms, layout shift 0.04. Measured on the seeded profile before the changes
below, the audit gave 21 of 100: largest contentful paint 4.0 s, total blocking
time 1.4 s, layout shift 4.8, 41,668 elements in the page. The score was set by
the home conversation being mounted whole.

## What a start consisted of

Measured on Linux with the seeded profile; the order and the waits are the
same on every system, the durations are not.

1. The process binds a small holding server (0.15 to 0.2 s) and serves the app's
   files from it. Every API request is held until the real app is built.
2. The backend build (imports, server object, routes) waited for the window's
   first paint, with a 12 s limit. The app answered as many milliseconds later
   as the paint report took to arrive, and 12 s later when it never came.
3. Missions, sessions and tasks waited up to another 12 s for the wake-word
   model. Until then their routes answered "not ready".
4. About ninety route groups are imported at the first request for each. A
   start asks for nineteen of them at once: nineteen imports on nineteen
   threads under one interpreter lock, and the first answers took 1.2 to 2.5 s
   on an empty profile. Two of those threads could also end up holding a module
   the other needed, and one import then failed. FastAPI then built each router's route table on the
   serving loop, 0.9 s over all of them.
5. The sidebar asks for the GitHub status of every coding thread on its own.
   Each answer launched git: 460 to 484 processes in a start with 259 threads
   in 12 repositories.
6. The home conversation mounted its whole history, a page per frame: 3.4 s of
   main-thread work on a fast processor and 15 to 27 s on a busy one for 150
   turns, after the window already looked ready.
7. Opening a coding thread walked the whole thread once per file reference an
   answer draws: 5.9 s of 9.9 s for a thread of 100 turns, on every visit.
8. At rest the skill watcher reloaded itself about 1.8 times a second: 14 to
   17 % of a processor core, and two events a second to every window.
9. A hidden helper window kept the shell and the backend running after the
   main window was closed. The next launch found an app that was "already
   running" and had no window.

## What changed on 2026-12-15

| Area | Change |
|---|---|
| Start order | With the Electron window (its own process) the backend build starts at once; an in-process window still paints first. Missions, sessions and tasks come up before the wake-model wait; ambient loops, brain, MCP and workflows still follow it. |
| Routes | Groups are imported one at a time. The groups the first screen asked for in earlier starts are imported as soon as the app answers, and give way to requests in flight. Groups asked for by a later click are imported in the background. Route tables are built on the worker that imported the group. |
| Serving loop | Session store, file watchers, the job ledger and the attention read no longer open, walk or import on the loop. |
| Git | One `for-each-ref` and one config read answer for every branch of a checkout for five seconds; the checked-out branch is kept per folder; a missing remote is an answer that is kept. |
| Skill watcher | An event counts only when the file's modification time or size changed. |
| Window | It is shown when the app's document arrives, not after its scripts ran. A hidden helper window no longer outlives the main window. |
| Launch after a quit | A running background service is asked to hand back before the first bind. |
| Updates | The app's modules are compiled at install and after an update, not at the next start. |
| Home conversation | The newest page is mounted; older pages follow when the reader scrolls to them, or all at once for a jump or a selection. |
| Coding thread | The thread is scanned once per state, not once per file reference. |
| First seconds | The request gate ends at the first click or key press; the per-thread badge reads no longer hold other reads back. |
| Files tab | The last listing stays on screen while it is read again. |

Seeded profile, warm restart, window 1.5 s after the process, median of three:

| Mark | Before | After | Before, CPU ×4 | After, CPU ×4 |
|---|---:|---:|---:|---:|
| `interactive` | 2,086 | 735 | 2,278 | 690 |
| `firstPaint` | 1,859 | 2,038 | 2,030 | 2,172 |
| `appMounted` | 2,581 | 2,324 | 2,850 | 2,640 |
| `composer` | 5,459 | 5,173 | 6,471 | 6,288 |
| `burstEnd` | 8,128 | 6,325 | 9,169 | 7,511 |
| `apiP50` | 630 | 401 | 914 | 601 |
| `apiP90` | 1,795 | 1,633 | 1,807 | 1,520 |
| `apiMax` | 2,679 | 2,332 | 3,188 | 2,007 |
| `longTasks` | 1,264 | 220 | 6,300 | 1,235 |
| `domNodes` | 41,814 | 5,169 | 41,814 | 5,169 |

`firstPaint` is 0.14 to 0.18 s later in this set-up; every other mark is
earlier or lower. The backend now builds while the window
starts, and here the page is loaded 1.5 s after the process, in the middle of
that work: the document is answered by an interpreter that is busy. Before,
the backend did nothing until the window had painted, which made the paint
quick and everything behind it late. A window that takes longer to start than
the backend takes to build, which is the expected case on a cold machine,
loads its page after that work instead.

Single runs vary by several hundred milliseconds on a shared machine. None of
this was measured on Windows or macOS, or in the Electron window.

## Still open, largest first

1. **A start still does its work in front of the person.** About 4 to 5 s of
   single-core work (imports, stores, route groups, first reads) lie between
   process start and a complete first screen. Two ways remove it from view
   rather than shorten it: keep the backend resident when the window closes, so
   opening is showing a warm window; and draw the last known first screen from
   a snapshot before the backend answers.
2. **Files are served by the busy interpreter.** The first paint above and
   every chunk of a first load after an update wait on the interpreter lock
   and on a shared thread pool. Serving the built UI from the shell process,
   or from a pool of its own, removes that.
3. **The first screen is 40 to 370 requests.** Done since:
   `GET /api/ui/first-screen` answers the first screen's reads in one request,
   and the sidebar reads all rows through
   `POST /api/agentic-ide/git/thread-status/batch`
   ([ADR-0049](adr/0049-responsive-serving-process.md), items 6 and 8).
4. **Reads that launch processes.** Opening a coding thread still launches 6
   to 32 processes (`git status`, `git diff`, `npm root -g`, a login probe); the
   answers should come from a snapshot per repository that a watcher keeps
   current.
5. **Imports in handlers.** 315 modules are still imported on the serving loop
   after the app answers, 100 to 400 ms at a time. The remaining ones measured
   in a start: the chat service build, the shared TLS context, the appshot
   shortcut, `lead_triggers`, `mobile.webpush`.
6. **Polling.** An idle window sends 64 to 123 requests a minute, among them
   the full thread list (432 kB) every 4 s on a coding view.
7. **The start bundle.** A first load fetched 134 scripts (2.0 MB compressed)
   in three lazy levels, with 270 kB of editor grammars and the strings of four
   unused languages folded in. A cold start asks for 15 script files since 7.2.0
   (ADR-0049, item 24); the size was not measured again.
8. **Side panel tabs** unmount on a switch, and the Files tree forgets which
   folders were open.
9. **Restarts.** Following main restarts the whole app, window included, 9 to
   16 times a day; a backend-only restart under a living window would not.
10. **Measured on the real thing.** No start has been measured end to end on
    Windows in the Electron window with real data. `startup_times.jsonl` starts
    its clock inside the process and has no marks from the shell.
