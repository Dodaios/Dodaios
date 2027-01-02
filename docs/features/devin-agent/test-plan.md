---
status: Draft
owner: "QA Lead"
reviewers: ["Tech Lead", "Security Lead"]
updated_at: "2026-11-28"
feature_size: "L"
---

# Test plan — devin-agent

Every acceptance criterion is tested with a fake Devin process before the bounded owner-account acceptance. The real account run is evidence about the third-party protocol, not a substitute for repeatable tests.

## Levels

| Level | Scope | Strategy |
|---|---|---|
| unit | Pure path, digest, mode, consent and session-state rules | No I/O. |
| integration | Chat store, process containment and web boundary | A throwaway real SQLite database and a fake child process; no mocked store. |
| contract | ACP frames, HTTP shapes and thread events | Compare producer and consumer shapes against the agreed contracts. |
| e2e | A complete local or Cloud turn | Start a fake CLI from the normal turn entry point. |
| component | Picker, dialogs, composer, timeline and approval card states | Render components in isolation from the screen manifest. |
| e2e-through-UI | The seven UX flows | Drive the rendered app against a fake backend and disposable chat store. |
| load | Numeric timing and resource targets | Timed fake turns and event streams; never spend credit to measure Dodaios overhead. |
| visual-regression | N/A | No approved baseline exists; component state assertions cover the screen manifest. |

## AC coverage

| AC (spec §5) | Named test | Level | Expected outcome |
|---|---|---|---|
| AC-01 | Browser sign-in connects both entries and names the account | integration + component | Both entries change without an app restart. |
| AC-02 | Missing CLI offers background installation and reports failure | integration + component | Progress and result appear; no turn starts until installed. |
| AC-03 | Expired sign-in keeps the draft and offers Connect | e2e-through-UI | No Devin turn starts; the message remains available. |
| AC-04 | Readiness and reopen make zero ACP session or prompt calls | contract + integration | No session starts, wakes or uses credit. |
| AC-05 | Local turn streams edits and stops on finish or question | e2e | Steps appear in order and edits stay in the selected folder. |
| AC-06 | Lost model falls back with notice | contract + component | The account's current model list wins and the person sees the fallback. |
| AC-07 | CLI failure retains work shown so far | e2e | The reason appears and the next send remains possible. |
| AC-08 | Cloud turn shows session and pull-request links | e2e + component | Messages and safe links appear as events arrive. |
| AC-09 | Unpushed or missing repository is disclosed before Cloud send | unit + e2e-through-UI | Cancel sends nothing; Send anyway never transfers local changes by itself. |
| AC-10 | Cloud account limit is shown without automatic retry | contract + e2e | Devin's reason appears once as an account limit. |
| AC-11 | Answer resumes the same cloud session | e2e | No second cloud session starts. |
| AC-11b | Quiet Cloud turn frees the thread and keeps one session | integration + e2e | After ten quiet minutes, the link remains and the next send resumes it. |
| AC-11c | Local history is sent only after a send-or-omit choice | unit + e2e-through-UI | Earlier local content never leaves before consent; new local turns ask again. |
| AC-12 | Unanswered edit or command request never auto-approves | contract + component + e2e | Approve/refuse is relayed; Stop or restart leaves nothing approved. |
| AC-12b | Offered mode applies and persists; unsupported Cloud mode is explained | integration + component | Ask is the safe fallback and a changed mode applies from the next action. |
| AC-12c | Cloud approval waits while the person is away | e2e + component | The card remains pending and answering later resumes the session. |
| AC-12d | Changed project settings require fresh folder trust | unit + integration + component | Cancel starts nothing; a new settings digest asks again. |
| AC-13 | Missing local folder requests a folder choice | e2e-through-UI | No local Devin process starts; draft stays. |
| AC-14 | Local Stop ends Devin and its child commands | integration + e2e | No later edit or command occurs; native conversation remains resumable. |
| AC-15 | Cloud Stop cancels the reply and warns about the remote session | integration + component | Warning and end-on-site link appear; no end is claimed. |
| AC-16 | Only Devin's end confirmation closes the cloud state | integration | Confirmed end is recorded; a later send may create a new session. |
| AC-16b | Restart retains an unconfirmed cloud link | integration + component | Reopen warns without waking; the next send targets the same session. |
| AC-17 | Native conversation resumes or replays allowed history | integration + e2e | Missing native session starts fresh with notice. |
| AC-18 | Provider switch carries allowed transcript and push notice | e2e | Cloud receives only consented history and is told local edits need a push. |
| AC-18b | Unverified handoff transfers only the conversation | contract + e2e-through-UI | No uncommitted changes are claimed to move; verified transfer asks first. |
| AC-19 | Headless token flow never opens a server browser or echoes token | integration + component | Token reaches CLI input only and survives through the CLI's own sign-in. |
| AC-19b | Only settings-authorized viewers may change the shared account | integration + component | Unauthorized viewer sees the name but cannot connect or sign out. |
| AC-20 | Base installation works without Devin CLI | integration | Start-up succeeds and both rows are installable, with no optional import failure. |

## Edge cases / error paths

Each error or authorization AC has its dedicated row above. Also test these boundary pairs:

- A folder's settings change between the trust dialog and its answer → reject stale trust; ask again, with no process started (AC-12d).
- Local events or git warnings change between Cloud consent and send → reject stale consent; no cloud session starts (AC-09/11c).
- The relay closes after Stop with no end confirmation → preserve the warning and same-session rule (AC-15/16).
- A WebSocket viewer reconnects after a quiet turn → persisted notices replay once and the cloud link remains (AC-11b/16b).
- An unsafe or token-bearing cloud URL arrives from the CLI → show a plain warning, never open it (AC-15).
- A remote viewer without settings authority submits a token → reject it before CLI input; never log or echo it (AC-19b).

## Test data

- Seed a fresh SQLite file per integration test with `agent_chat_sessions`, `agent_chat_provider_conversations`, `devin_thread_state` and `devin_folder_trust`; open a pre-feature database in a separate migration compatibility test.
- Use a disposable folder and git repository for clean, dirty, untracked, unpushed, no-remote and branch-missing states. No real project content is copied into fixtures.
- The fake CLI records every ACP request, offers configurable modes/models and emits approval, quiet, limit, link, end, crash and handoff responses. It is a real child process where containment matters.
- Reset the SQLite file, folder and process tree per test; no fake cloud session survives a suite. The bounded real-account run uses the owner's own disposable test repository and records only redacted protocol facts.

## NFR validation (load)

- Send-to-CLI overhead: 20 sequential fake turns at 1 turn per second; measure Dodaios' p95 from send to CLI prompt, excluding CLI start/model time, and require ≤1500 ms.
- Event delivery: stream 20 fake turns with 10 events each over 20 seconds; measure p95 from backend receipt to thread event and require ≤500 ms.
- Local Stop: run 20 fake turns with a child command, stop each once; require zero edits or commands after 5 seconds.
- Cloud Stop: run 20 fake turns, stop each once; require reply cancellation, warning and link within 15 seconds, without an end claim.
- Readiness: open and reopen 20 threads over 20 seconds; require zero new/loaded sessions and zero prompts.
- One-cloud-session invariant: send two messages in each of 20 quiet-thread cases; require at most one possibly live session per thread.
- Quiet handoff: advance a fake clock to ten minutes without news in 20 cases; require the thread free and the link retained at that boundary.
- Base start-up: compare 20 starts with the CLI absent against the pre-feature baseline; require zero additional synchronous Devin work on the start-up path.
- Platform and headless matrix: run each fake-driven scenario once per Windows, macOS and Linux path branch; require 3 of 3 and zero server-browser attempts.
- Locales: check every new string in every supported locale; require 100% key parity.

## CI placement

- Every PR: unit, integration, contract and component suites, including local process containment and headless token handling.
- Before release: e2e, e2e-through-UI and timed load scenarios on the supported platform matrix. The bounded owner-account acceptance is manual and is recorded separately from CI.
