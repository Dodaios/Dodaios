---
status: Draft
owner: "GVRO"
reviewers: ["Tech Lead", "Security Lead"]
updated_at: "2026-11-28"
feature_size: "L"
target_surfaces: [backend-service, web-frontend]
---

# Software Architecture Document — devin-agent

> **Spec:** [spec.md](./spec.md) · **Glossary:** [CONTEXT.md](./CONTEXT.md) · **Flows:** [ux-flows.md](./ux-flows.md)

## 1. Introduction and goals

**Intent.** Add Devin as two thread coding agents, **Devin** (Cognition's agent working on the thread's project folder on the computer running Dodaios) and **Devin Cloud** (the same agent in a cloud session on Cognition's machines). Both use the person's own Devin sign-in held by the Devin CLI. They sit next to the coding agents Dodaios already drives, with the same picker, approval cards, Stop, continuation and switching, on Windows, macOS and Linux, including a server with no screen.

**Top-3 quality goals (1-liners; full scenarios in §10):**

1. **Spend safety:** no credit is used without a message from the person, a thread never starts a second cloud session while the first may exist, and Stop cancels the reply while warning that the cloud session may keep using credit.
2. **Control:** Devin edits and runs only what its mode and the person's approvals allow, and a project's own Devin settings run nothing before the folder is trusted.
3. **Parity:** Devin behaves like the other coding agents in every place they already appear, on all three operating systems, and the base install is unchanged without the Devin CLI.

**Stakeholders.**

| Role | Interest | Sign-off owner? |
|---|---|---|
| Person | Works with Devin and Devin Cloud in threads | No |
| Remote viewer | Uses Devin on a Dodaios server with no screen | No |
| GVRO (owner) | Ships in the fork, then proposes upstream | Yes |
| Tech Lead | SAD approval | Yes |
| Security Lead | Security review required by spec §6.1 | Yes |

- Decision override: the repository rule against naming other coding agents' products is read with `docs/legal/TRADEMARK.md` — rationale: an integration must name what it connects to, so "Devin" appears in the picker rows, their logo, the sign-in row, the docs and in code identifiers (module, runner, table and log names), exactly as the existing coding agents' names do; paths quoted from Cognition's own install layout are kept verbatim. Upstream acceptance stays an open risk (§11).

## 2. Constraints

**Technical.**
- Backend: Python 3.11+ (`pyproject.toml`), asyncio. The frontend is the existing React 18 + Vite + Zustand app in `dodaios/ui/web/frontend`.
- The Devin CLI is a closed third-party binary. Measured on the owner's computer: version 3000.15.14, bundled inside Devin Desktop at `…/Programs/Devin/resources/app/extensions/windsurf/devin/bin/devin.exe` and not on the path. Its machine interface is the Agent Client Protocol (`devin acp`, JSON-RPC over stdio). Its plain-text print mode emits no structured events.
- `devin acp` advertises `loadSession`, session list, delete and close (with a force flag), a `devin-browser` sign-in method, mid-turn prompts and a handoff ("pickup") capability. `devin acp --cloud` relays ACP to Devin's cloud but advertises no session close or delete; it exits at once with "Not logged in" when nobody is signed in.
- Repository rules (`AGENTS.md`): every subprocess passes `NO_WINDOW_CREATIONFLAGS` and reads UTF-8; nothing new on the boot critical path; never swallow an exception; config only through `dodaios/core/config_writer.py`; secrets only through `get_secret`; every feature ships on Windows, macOS and Linux and on a server with no screen, and the base install boots without optional extras.
- Probes against paid services spend real money: tests use fakes, and the manual acceptance run sends single turns.

**Organisational.**
- One owner (GVRO) working with coding agents. Fork first (`GVRO2/Dodaios`), then an upstream proposal (`Dodaios/Dodaios`).
- Size L, route full: every SDD stage runs.

**Conventions.**
- `AGENTS.md` and the docs it routes to (`docs/ci-pipeline.md`, `docs/os-parity.md`, `docs/agent-done-gate.md`).
- Coding agents are registered once in the Agentic IDE registry (`dodaios/workspace/agents.py`) and in the chat catalog (`dodaios/agent_chat/catalog.py`). New UI text goes through the locale catalogs in every supported locale.
- Tests in `tests/unit/…`, fakes in `tests/fakes/`.

**Regulatory / external.**
- Third-party names and logos are used only to identify what an integration connects to (`docs/legal/TRADEMARK.md`). A new logo needs a ledger row (`scripts/ci/check_brand_logos.py`).
- Cognition's terms govern the person's Devin account and its credit. Dodaios stores no Devin credential.

## 3. Context and scope

Dodaios drives Devin on the person's behalf. The person writes in a thread; Dodaios starts the Devin CLI, which works on the local folder (Devin) or relays to a cloud session (Devin Cloud), and shows Devin's work in the thread. The trust boundary sits at the Devin CLI's process: everything Devin sends back (text, tool calls, file paths, links) is data to show or to check, never an instruction to Dodaios.

<!-- brownfield: coding agents are local CLIs driven per turn (runner_cli), two external runtimes are driven over ACP for Society agents only (agent_runtimes + runner_acp), and threads keep one native conversation per coding agent. -->

**External systems (in / out):**

| Actor or system | Type | Interaction |
|---|---|---|
| Person | Person | Picks Devin or Devin Cloud, writes tasks, approves actions, presses Stop |
| Remote viewer | Person | Same, from another device; signs Devin in by pasting a token on a server with no screen |
| Devin CLI | System (external, local process) | Spoken to over ACP on stdio; holds the Devin sign-in; runs the local agent or the cloud relay |
| Devin service | System (external, Cognition) | Reached only by the Devin CLI: models, sign-in, cloud sessions, credit |
| Git hosting of the project | System (external) | Where Devin Cloud reads the repository and opens pull requests; Dodaios only reads the local folder's git state |
| Cognition's installer | System (external) | Downloaded and run to install the Devin CLI |
| Person's browser | System (local) | Opens Devin's sign-in, cloud session pages and pull requests |

**C4 Context (L1):**

```mermaid
C4Context
    title devin-agent — System Context

    Person(person, "Person", "Works in threads on the computer running Dodaios")
    Person(viewer, "Remote viewer", "Uses Dodaios from another device")
    System(dodaios, "Dodaios", "Desktop assistant that drives coding agents in threads")
    System_Ext(cli, "Devin CLI", "Cognition's agent program, local agent and cloud relay")
    System_Ext(devin, "Devin service", "Cognition's models, sign-in, cloud sessions and credit")
    System_Ext(git, "Git hosting", "The project's remote repository and pull requests")
    System_Ext(browser, "Browser", "Devin sign-in, cloud session pages, pull requests")

    Rel(person, dodaios, "Writes tasks, approves, stops")
    Rel(viewer, dodaios, "Same, remotely; pastes a sign-in token")
    Rel(dodaios, cli, "Drives turns", "ACP over stdio")
    Rel(cli, devin, "Models, sign-in, cloud sessions", "HTTPS and WebSocket")
    Rel(devin, git, "Reads repositories, opens pull requests")
    Rel(dodaios, browser, "Opens sign-in and links")
```

## 4. Solution strategy

**Target surfaces.** `backend-service` (the Python backend that plans turns, owns the Devin CLI processes and stores thread state) and `web-frontend` (the React interface the desktop window and remote viewers load). The desktop shell is unchanged. UI architecture: the existing single-page app; the new dialogs and notices join the thread view and Settings. No new page, route shape or state library (inline, below the gate).

**Top strategic choices (the seeds for ADRs):**

1. **One protocol for both entries: ACP through the Devin CLI** ([ADR-0001](./adr/0001-drive-both-devin-entries-over-acp-through-the-devin-cli.md)). `devin acp` for Devin and `devin acp --cloud` for Devin Cloud, driven by the existing transport-free ACP client. It gives structured text, steps, tool calls, approval requests, resume and cancel without parsing prose, and Cognition versions it for embedding hosts. The sign-in stays in the Devin CLI ([ADR-0011](./adr/0011-sign-in-through-the-devin-cli-login-in-the-account-flow.md)).
2. **Devin is a thread coding agent planned by the CLI runner, not a Society runtime** ([ADR-0003](./adr/0003-plan-devin-turns-in-the-thread-cli-runner-on-one-registry-entry.md)). One Agentic IDE registry entry, two catalog rows and two runners. The CLI runner keeps owning the process: spawn, containment, cancel, resume-lost retries, approvals.
3. **Spend safety by construction.** The local agent runs inside the process Dodaios contains ([ADR-0002](./adr/0002-run-the-local-devin-agent-in-process-inside-the-turn-container.md)). No Devin process is warmed or exercised ([ADR-0004](./adr/0004-never-warm-or-exercise-a-devin-process.md)). A cloud relay outlives a quiet turn only as watched parked work, at most one per thread and at most 6 hours ([ADR-0006](./adr/0006-keep-the-cloud-relay-watching-after-a-quiet-turn-as-parked-work.md)). Stop cancels the cloud reply and warns that the session may keep using credit, with a link to end it on Devin's site ([ADR-0007](./adr/0007-cancel-the-cloud-reply-on-stop-and-show-the-session-warning.md)).
4. **Control stays with the person.** The modes Devin offers per session (today Ask, Plan, Code, Smart, Bypass) are the Devin runners' permission ladder, and every approval request Devin sends reaches the thread card ([ADR-0005](./adr/0005-use-devins-own-modes-as-the-runner-ladder-and-relay-every-approval.md)). A folder's own Devin settings run only after a Dodaios-side trust keyed on their content ([ADR-0008](./adr/0008-gate-a-folders-devin-settings-behind-a-trust-keyed-on-their-content.md)). Nothing local goes to the cloud without one dialog fed by read-only git checks ([ADR-0010](./adr/0010-hold-a-new-cloud-session-behind-one-dialog-fed-by-read-only-git-checks.md)). Moving between the entries uses Devin's handoff only after its transfer behaviour is verified; otherwise it sends the conversation so far ([ADR-0009](./adr/0009-move-work-between-devin-entries-with-devins-handoff-or-the-transcript.md)).

## 5. Building block view

The feature follows the existing layering: the catalog and the IDE registry describe what can be picked, the CLI runner owns every coding-agent process, and the ACP client translates one turn. Devin adds a planner next to the other CLI planners, a small Devin CLI helper module (binary, sign-in, models, install), two gates that run before a turn starts, and a cloud watcher built on the parked-work pattern. Nothing is imported at boot: every module loads when a Devin row is listed or a Devin turn is planned. Three spec behaviours ride on existing mechanisms: a missing or vanished folder (AC-13) is a planner refusal of the kind the composer already answers with the folder chooser; an expired sign-in (AC-03) is a planner refusal before any process starts, so the composer keeps the message as it does for any refused send; and the line telling Devin Cloud that local edits reach it only once pushed (AC-18) joins the opening context the thread handoff already writes for a switched agent (`thread_handoff.opening_prompt`).

**Internal decomposition:**

```
dodaios/
├── workspace/
│   ├── agents.py              + "devin" registry entry (binary, install methods, homepage, aliases)
│   └── devin_cli.py           NEW: resolve the binary (path, installer folders, Devin Desktop bundle),
│                                   sign-in status and account name, models list, version
├── agent_chat/
│   ├── catalog.py             + rows "devin" (runner devin-cli) and "devin-cloud" (runner devin-cloud-cli)
│   ├── permissions.py         + the Devin ladder: ask (default), plan, code, smart, bypass
│   ├── devin_gates.py         NEW: folder trust (settings digest) and the cloud send check
│   │                               (git state, local-history consent)
│   ├── devin_watch.py         NEW: cloud relay kept after a quiet turn (parked-work pattern); on boot
│   │                               saved cloud state only shows "may still be working", nothing is reconnected
│   ├── store.py               + tables devin_folder_trust and devin_thread_state (mode, cloud link,
│   │                             history choice, accepted git-check digest); the existing
│   │                               per-provider conversation table keeps each native conversation id
│   └── runner_cli/
│       ├── devin.py           NEW: plan_devin / plan_devin_cloud -> CliPlan(argv, env, acp=DevinAcpTurn)
│       ├── plans.py           + register the two planners; a per-plan quiet limit (10 min for Devin Cloud)
│       ├── drive.py           + a quiet Devin Cloud turn ends as "still working" instead of an error, and its
│       │                           process, container and ACP turn are handed to devin_watch instead of killed
│       └── base.py            + CLI_BINARIES for both runners
├── agent_runtimes/
│   └── acp.py                 + hooks DevinAcpTurn uses: set mode and model, close, pickup
├── agent_accounts.py          + Devin login argv (browser, or manual token on a server with no screen)
└── ui/web/
    ├── cli_routes.py          (background install job reused as-is)
    └── frontend/src/components/agentic/threads/
        ├── DevinTrustDialog.tsx      NEW (SCR-07)
        └── DevinCloudSendDialog.tsx  NEW (SCR-08)
```

**C4 Container (L2):**

```mermaid
C4Container
    title devin-agent — Containers

    Person(person, "Person")
    Person(viewer, "Remote viewer")

    Container_Boundary(dodaios, "Dodaios") {
        Container(web, "Web interface", "React single-page app", "Thread view, agent picker, Devin dialogs, Settings accounts")
        Container(api, "Backend service", "Python, asyncio", "Plans turns, owns Devin CLI processes, gates, cloud watcher")
        ContainerDb(db, "Chat store", "SQLite", "Threads, events, per-agent conversations, folder trust, Devin Cloud thread state")
    }

    System_Ext(cli, "Devin CLI", "devin acp, local agent or cloud relay")
    System_Ext(devin, "Devin service", "Models, sign-in, cloud sessions")

    Rel(person, web, "Uses")
    Rel(viewer, web, "Uses remotely")
    Rel(web, api, "Sends messages, answers dialogs and approvals", "HTTP and event stream")
    Rel(api, db, "Reads and writes")
    Rel(api, cli, "Spawns per turn, drives", "ACP over stdio")
    Rel(cli, devin, "Calls", "HTTPS and WebSocket")
```

## 6. Runtime view

**Critical flow 1: a local Devin turn**

```mermaid
sequenceDiagram
    actor Person
    participant Web as Web interface
    participant Api as Backend service
    participant Db as Chat store
    participant Cli as Devin CLI

    Person->>Web: sends a task on Devin
    Web->>Api: message for the thread
    Api->>Db: reads folder trust and the thread's Devin conversation
    alt folder brings Devin settings not trusted as they are now
        Api-->>Web: asks for folder trust
        Web-->>Person: folder trust dialog
        Person->>Web: trusts the folder
        Web->>Api: trust answer
        Api->>Db: records trust with the settings digest
    end
    Api->>Cli: starts devin acp in-process inside the turn container
    Api->>Cli: initialize, load or new session, set mode and model
    Api->>Cli: prompt with the task
    loop while Devin works
        Cli-->>Api: text, plan, tool calls and results
        Api-->>Web: thread events
        opt Devin asks approval
            Cli->>Api: permission request
            Api-->>Web: approval card
            Person->>Web: approves or refuses
            Web->>Api: answer
            Api->>Cli: answer
        end
    end
    Cli-->>Api: prompt result
    Api->>Db: stores the conversation id for this thread and entry
    Api-->>Web: turn finished
```

**Critical flow 2: a Devin Cloud turn that goes quiet, is watched, and is stopped**

```mermaid
sequenceDiagram
    actor Person
    participant Web as Web interface
    participant Api as Backend service
    participant Watch as Cloud watcher
    participant Cli as Devin CLI relay

    Person->>Web: sends a task on Devin Cloud
    Web->>Api: message for the thread
    Api->>Api: read-only git checks and history consent
    opt unpushed changes, no remote, or local history not yet allowed
        Api-->>Web: cloud send dialog
        Person->>Web: sends anyway
        Web->>Api: answer
    end
    Api->>Cli: starts devin acp --cloud
    Api->>Cli: initialize, new session, prompt
    Cli-->>Api: messages and the cloud session link
    Api-->>Web: thread events with the link
    Note over Api,Cli: 10 minutes with no news
    Api-->>Web: turn ends as Devin Cloud still working
    Api->>Watch: hands over the relay as parked work
    Cli-->>Watch: later messages and pull requests
    Watch-->>Web: fills the thread
    Person->>Web: presses Stop
    Web->>Api: stop
    Api->>Watch: stop the current reply
    Watch->>Cli: cancel the reply
    Watch-->>Web: session may still work and use credit, link to end it
    Watch->>Cli: ends the relay process
```

### US-01 — Connect Devin

```mermaid
sequenceDiagram
    actor User as user
    participant UI as ui
    participant Svc as service
    participant Ext as external-system
    Note over UI,Svc: precondition: the picker or Settings accounts is open
    UI->>Svc: asks whether Devin is installed and signed in
    Svc->>Ext: looks for the Devin CLI and reads its sign-in status (read only)
    alt not installed
        Svc-->>UI: both entries not installed, install offered
        User->>UI: chooses Install
        UI->>Svc: start the install
        Svc->>Ext: runs Cognition's installer in the background
        alt installer succeeds
            Svc-->>UI: progress, then installed, entries checked again
        else installer fails
            Svc-->>UI: the reason, entries stay not installed
        end
    else installed, not signed in
        Svc-->>UI: entries need sign-in
        User->>UI: chooses Connect
        alt computer with a screen
            Svc->>Ext: starts the browser sign-in
        else server with no screen
            Svc-->>UI: token dialog
            User->>UI: pastes the token
            UI->>Svc: token
            Svc->>Ext: hands the token to the sign-in on its input only
        end
        Ext-->>Svc: signed in, account name
        Svc-->>UI: both entries connected, account named
    end
    Note over Svc,Ext: postcondition: no Devin conversation or cloud session was started
```

Covers AC-01, AC-02, AC-04 (no session started by checks), AC-20 (the not-installed branch on a base install).

### US-02 — Work with Devin on my files

```mermaid
sequenceDiagram
    actor User as user
    participant UI as ui
    participant Svc as service
    participant Store as data-store
    participant Ext as external-system
    User->>UI: sends a task on Devin with a mode and a model
    UI->>Svc: message for the thread
    alt no project folder or the folder is gone
        Svc-->>UI: asks for a folder, nothing started
    else sign-in missing or expired
        Svc-->>UI: needs sign-in, message kept in the composer
    else folder brings Devin settings not trusted as they are now
        Svc-->>UI: folder trust question
        User->>UI: trusts or cancels
        UI->>Svc: answer
        Note over Svc,Store: persists folder trust with the settings digest
    end
    Svc->>Store: reads the thread's Devin conversation for this entry
    Svc->>Ext: starts the local agent in the turn container, opens or loads the session, sets mode and model
    alt the chosen model is no longer offered
        Ext-->>Svc: falls back to Devin's default
        Svc-->>UI: notice about the model
    end
    Svc->>Ext: sends the task
    loop while Devin works
        Ext-->>Svc: text, plan, file and command steps
        Svc-->>UI: thread events as they arrive
    end
    alt Devin finishes or asks a question
        Ext-->>Svc: result
        Note over Svc,Store: persists the conversation id for this thread and entry
        Svc-->>UI: turn finished
    else Devin's program ends unexpectedly or cannot open the folder
        Svc-->>UI: turn ends with the reason, work so far kept
    end
```

Covers AC-03, AC-05, AC-06, AC-07, AC-12d, AC-13.

### US-03 — Hand a task to Devin Cloud

```mermaid
sequenceDiagram
    actor User as user
    participant UI as ui
    participant Svc as service
    participant Store as data-store
    participant Ext as external-system
    User->>UI: sends a task on Devin Cloud
    UI->>Svc: message for the thread
    Svc->>Store: reads the thread's cloud state (watched session, history consent)
    alt a cloud session of this thread may still exist, including after Stop
        opt local turns happened since
            Svc-->>UI: send those turns or only the message
            User->>UI: chooses
        end
        Svc->>Ext: sends the message into the same cloud session
    else a new cloud session would start
        Svc->>Svc: read-only git checks of the folder
        opt unpushed changes, no remote, no folder, or local history not yet allowed
            Svc-->>UI: cloud send dialog listing what holds
            User->>UI: sends anyway or cancels
            UI->>Svc: answer
            Note over Svc,Store: persists the history consent for the thread
        end
        Svc->>Ext: starts the cloud relay, opens a session, sends the task
    end
    alt the account cannot start or continue (no access, no credit, payment, limit)
        Ext-->>Svc: Devin's reason
        Svc-->>UI: account limit notice, nothing retried
    else the session works
        Ext-->>Svc: messages, the session link, pull requests
        Note over Svc,Store: persists the cloud session link for the thread
        Svc-->>UI: thread events, links
        alt Devin finishes or waits for the person
            Svc-->>UI: turn ends
        else 10 minutes with no news
            Svc-->>UI: turn ends as still working, thread free
            Note over Svc,Store: persists the cloud link in Devin thread state
        end
    end
```

Covers AC-08, AC-09, AC-10, AC-11, AC-11b, AC-11c. The quiet branch continues in "Critical flow 2" above.

### US-04 — Decide what Devin may do

```mermaid
sequenceDiagram
    actor User as user
    participant UI as ui
    participant Svc as service
    participant Store as data-store
    participant Ext as external-system
    User->>UI: picks one of the modes Devin offers
    UI->>Svc: mode for the thread
    Note over Svc,Store: persists the thread's Devin mode
    Svc->>Ext: applies the mode from Devin's next action
    alt Devin Cloud does not accept a mode
        Svc-->>UI: approvals follow the account's cloud settings
    end
    Ext->>Svc: asks approval for an edit or a command
    Svc-->>UI: approval card
    alt person approves
        User->>UI: approves
        UI->>Svc: answer
        Svc->>Ext: allowed
    else person refuses
        User->>UI: refuses
        Svc->>Ext: refused, Devin is told
    else nobody answers
        Note over Svc,Ext: the turn stays open, nothing is approved
        alt person presses Stop
            Svc->>Ext: refused, turn stopped
        else Dodaios restarts
            Svc-->>UI: turn shown as interrupted, nothing approved
        else cloud session and the person is away
            Svc-->>UI: Devin Cloud waiting for approval
        end
    end
```

Covers AC-12, AC-12b, AC-12c.

### US-05 — Stop Devin

```mermaid
sequenceDiagram
    actor User as user
    participant UI as ui
    participant Svc as service
    participant Store as data-store
    participant Ext as external-system
    User->>UI: presses Stop
    UI->>Svc: stop the thread's turn
    alt local Devin
        Svc->>Ext: cancels the prompt
        Svc->>Svc: ends the turn container, Devin and every command it started
        Svc-->>UI: turn stopped, next message continues the same conversation
    else Devin Cloud
        Svc->>Ext: cancels the current reply
        Svc-->>UI: session may still be working and using credit, link to end it
        opt Devin later confirms an end
            Note over Svc,Store: persists the session as ended, link kept
            Svc-->>UI: session ended
        end
        Svc->>Ext: ends the relay
    end
    Note over Svc,Store: on restart, a saved watched row only shows may still be working, nothing reconnects
```

Covers AC-14, AC-15, AC-16, AC-16b.

### US-06 — Continue and switch

```mermaid
sequenceDiagram
    actor User as user
    participant UI as ui
    participant Svc as service
    participant Store as data-store
    participant Ext as external-system
    User->>UI: sends the next message
    UI->>Svc: message for the thread
    Svc->>Store: reads the thread's last entry and its Devin conversation
    alt same entry as the last turn
        Svc->>Ext: loads the same Devin conversation
        alt Devin no longer has it
            Ext-->>Svc: conversation not found
            Svc->>Ext: new conversation with the history so far
            Svc-->>UI: person told
        end
    else switched between Devin and Devin Cloud
        alt handoff is offered and transfer verified for this direction
            opt going to the cloud
                Svc-->>UI: exact content leaving the computer, confirm or cancel
                User->>UI: confirms
            end
            Svc->>Ext: hands the work over
        else handoff unavailable or unverified
            Svc-->>UI: told only conversation moves and uncommitted changes stay local
            Svc->>Ext: new conversation with the history so far
        end
    else switched from another coding agent
        opt going to Devin Cloud with local turns not yet allowed
            Svc-->>UI: cloud send dialog
            User->>UI: sends, starts without it, or cancels
        end
        Svc->>Ext: new conversation with the history so far and the push notice for Devin Cloud
    end
    Note over Svc,Store: persists the conversation id for the new entry
```

Covers AC-17, AC-18, AC-18b.

### US-07 — Use Devin on a server with no screen

```mermaid
sequenceDiagram
    actor User as user
    participant UI as ui
    participant Svc as service
    participant Ext as external-system
    User->>UI: remote viewer opens Settings accounts
    UI->>Svc: asks to connect Devin
    alt not allowed to change Dodaios settings
        Svc-->>UI: sign-in shown, not changeable
    else allowed
        Svc-->>UI: every Devin thread here will use this account and its credit
        User->>UI: continues
        Svc-->>UI: token dialog, never a browser on the server
        User->>UI: pastes the token from their own device
        UI->>Svc: token
        Svc->>Ext: hands the token to the sign-in on its input only
        alt token accepted
            Ext-->>Svc: signed in, account name
            Svc-->>UI: connected, account named, holds after a restart
        else token refused
            Svc-->>UI: error, token not shown back
        end
    end
```

Covers AC-19, AC-19b.

### AC coverage of §6

| AC | Shown by |
|---|---|
| AC-01, AC-02, AC-20 | US-01 |
| AC-03, AC-05, AC-06, AC-07, AC-12d, AC-13 | US-02 |
| AC-04 | US-01 postcondition; non-runtime otherwise (nothing happens at start-up, open or reopen, tested by the absence of any Devin request) |
| AC-08, AC-09, AC-10, AC-11, AC-11b, AC-11c | US-03, with the quiet branch in Critical flow 2 |
| AC-12, AC-12b, AC-12c | US-04 |
| AC-14, AC-15, AC-16, AC-16b | US-05, Critical flow 2 |
| AC-17, AC-18, AC-18b | US-06 |
| AC-19, AC-19b | US-07 |

Flags for design: none new. Every participant maps to a §5 container (ui = web interface, service = backend service, data-store = chat store, external-system = Devin CLI and the Devin service behind it).


## 7. Deployment view

No new deployment unit. Devin runs as child processes of the existing backend: one `devin acp` per local turn inside that turn's process container, and one `devin acp --cloud` per cloud turn, kept as a watched relay for at most 6 hours. A permission request that arrives while the relay is watched opens the thread's approval card and the session waits for the answer; the watcher ends when Devin finishes or asks a question, the session sleeps, the person stops, Dodaios closes, or 6 hours pass. A thread holds at most one Devin process at a time. On a server with no screen the same processes run, and sign-in uses the manual token flow. Dodaios' shutdown ends every Devin process it started.

**Monitoring:**
- Structured log lines with `module=devin` for: turn start and end with the outcome, cloud relay handed to the watcher, watcher end reason, stop outcome (confirmed, unconfirmed), gate questions asked and answered. No prompt text, no tokens.
- The thread itself is the person's monitor: notices for still working, unconfirmed stop and account limits.

**Scaling thresholds:**
- One person's threads on one computer; the cap is one Devin process per thread, under the existing CLI runner limits.
- The watcher makes no model calls of its own; six hours caps the longest relay.

## 8. Crosscutting concepts

| Concept | Convention | Where defined |
|---|---|---|
| Process ownership | Every Devin process is spawned by the CLI runner inside a process container (Job Object on Windows, process group on POSIX), with `NO_WINDOW_CREATIONFLAGS` and UTF-8 reads | `AGENTS.md`, `dodaios/core/process_tree.py`, [ADR-0002](./adr/0002-run-the-local-devin-agent-in-process-inside-the-turn-container.md) |
| Spend safety | Only a person's message starts, loads, resumes or prompts a Devin session; read-only probes (installed, signed in, account, models, a known session's status) are the only calls otherwise | spec AC-04, [ADR-0004](./adr/0004-never-warm-or-exercise-a-devin-process.md) |
| Error handling | Devin's own reasons are shown in plain language; account limits are a notice kind of their own, never an error that is retried; resume-lost retries fresh with the transcript (existing marker) | `dodaios/agent_chat/runner_cli/turn.py` |
| Approvals | Every ACP permission request reaches the thread card; nothing is answered for the person; a pending request survives neither Stop nor a restart | [ADR-0005](./adr/0005-use-devins-own-modes-as-the-runner-ladder-and-relay-every-approval.md) |
| Secrets | Dodaios stores no Devin credential; a pasted sign-in token goes only to the Devin CLI's stdin, never to argv, logs, events or config | `AGENTS.md`, [ADR-0011](./adr/0011-sign-in-through-the-devin-cli-login-in-the-account-flow.md) |
| Configuration | No new config field; `devin_thread_state` holds the mode, cloud link and history choice for any coding thread, and `devin_folder_trust` holds settings digests | `dodaios/agent_chat/store.py` |
| Boot path | Nothing Devin-related loads at start-up; the binary is looked up when a picker lists Devin | `AGENTS.md` |
| Internationalisation | Every new text in every supported locale; Devin's own messages are shown as Devin wrote them | locale catalogs, parity tests |
| Third-party names | "Devin" appears in the picker rows, their logo, the sign-in row, the docs and code identifiers, as the existing coding agents' names do (nominative use, §1 override) | `docs/legal/TRADEMARK.md` |
| Observability | `module=devin` log lines listed in §7 | here |

## 9. Architecture decisions

| # | Title | Status | Section |
|---|---|---|---|
| 0001 | Drive both Devin entries over ACP through the Devin CLI | Accepted | §4 |
| 0002 | Run the local Devin agent in-process inside the turn container | Accepted | §4 |
| 0003 | Plan Devin turns in the thread CLI runner on one registry entry | Accepted | §4, §5 |
| 0004 | Never warm or exercise a Devin process | Accepted | §4, §8 |
| 0005 | Use Devin's own modes as the runner ladder and relay every approval | Accepted | §4, §8 |
| 0006 | Keep the cloud relay watching after a quiet turn, as parked work | Accepted | §4, §6 |
| 0007 | Cancel the cloud reply on Stop and show the session warning | Accepted | §4, §6 |
| 0008 | Gate a folder's Devin settings behind a trust keyed on their content | Accepted | §4, §5 |
| 0009 | Move work between Devin entries with Devin's handoff, or the transcript | Accepted | §4 |
| 0010 | Hold a new cloud session behind one dialog fed by read-only git checks | Accepted | §4, §6 |
| 0011 | Sign in through the Devin CLI login in the account flow | Accepted | §3, §4 |

ADR files live under `docs/features/devin-agent/adr/NNNN-<title>.md`.

## 10. Quality requirements

**QG-1. Spend safety**
- **When:** Dodaios checks whether Devin is installed and signed in, starts, restarts, opens or reopens a thread, or prepares agents ahead of a first message.
- **Then:** "0 sessions started or woken, 0 prompts sent" (spec §6, credit used by connection checks, start-up, warm-up and reopened threads); "≤ 1" cloud sessions working at once per thread; Stop on Devin Cloud cancels the reply and shows the warning and link in "≤ 15 s".
- **How verify:** unit tests over the planners and the warm path with a fake Devin CLI that records every ACP request; automated tests of AC-11b and AC-16b (a second message while a session is watched, and after a restart with a saved watcher row); an automated test that Stop cancels and does not claim the cloud session ended, plus one that records a later confirmed end; one manual Stop on the owner's account.

**QG-2. Control**
- **When:** Devin in Ask mode wants to edit or run a command; a folder brings Devin settings not trusted as they are now; the person presses Stop during a local turn.
- **Then:** the approval card decides and nothing is approved without an answer; nothing starts before the trust answer; "no further edit or command after Stop, background part of Devin included" within "≤ 5 s".
- **How verify:** a fake Devin CLI that asks permissions and spawns a child that keeps writing; assert the child is gone and the file stops changing; one manual run on Windows.

**QG-3. Parity and responsiveness**
- **When:** a turn is sent to Devin, Devin streams steps, and the feature runs on each operating system, with and without the Devin CLI.
- **Then:** on a server with no screen "AC-19 passes, 0 attempts to open a browser"; Dodaios' own time from send to the task reaching Devin "≤ 1500 ms" p95; a Devin message or step reaching the thread "≤ 500 ms" p95; "0 ms added on the start-up path"; "3 of 3 (Windows, macOS, Linux)"; "100% of new texts in every supported locale"; a quiet cloud turn frees the thread "after 10 min with no news from Devin".
- **How verify:** an automated test of the sign-in flow with no display that asserts no browser launch; a timed run over 20 turns against the fake; the start-up timing test; per-platform unit tests for binary resolution and install methods; the locale parity gate.

## 11. Risks and technical debt

| Risk / debt | Severity | Mitigation | Owner |
|---|---|---|---|
| Devin's ACP extensions this design relies on (setting the mode and model, the handoff method, the shape of approval requests) were advertised but not yet exercised in a signed-in session | High | First implementation task: sign in once and record a protocol transcript with a local session (no cloud session; at most one one-line prompt on the owner's own plan); build fakes from it and use transcript fallback until handoff transfer is verified | Tech Lead |
| A Devin CLI update changes its ACP extensions | Medium | Capabilities are read from `initialize`, never from version strings; a missing capability falls back as above; the runtime-version pin check covers the Devin CLI | Tech Lead |
| Devin Desktop or the person's terminal keeps the shared Devin daemon running, and a thread resumes a session open there | Low | Dodaios never uses the daemon process model; a session held by another program is Devin's own conflict, shown as Devin reports it | Tech Lead |
| Upstream rejects a new agent named after a third-party product | Medium | Nominative use per the trademark page, the same pattern as the existing coding agents; the fork ships regardless | GVRO |
| Plan eligibility for the local CLI and cloud sessions differs by Devin plan | Medium | Devin's refusal is shown as an account limit (AC-10); nothing is promised per plan | GVRO |
| The sandbox option is not supported on Windows | Low | Not used; Devin's own modes and the folder trust give the control | Tech Lead |
| Resolved 2026-11-28: the cloud connection has no close, so Stop on Devin Cloud cancels and always shows the warning with the link (ADR-0007) | Low | Recheck capabilities when the CLI version changes; never claim an end without confirmation | Tech Lead |
| Open architectural decision: do Devin's modes and approval requests reach the thread for Devin Cloud (spec §8 OQ2); cloud modes appear only inside a session | Open question | Resolve in the first Devin Cloud acceptance run; the planner reads the modes the session offers and ADR-0005's notice covers none | Tech Lead |
| Resolved 2026-11-28: the repository goes as a repository mention in the prompt and the branch in the opening context (spec §8) | Low | Covered by the cloud planner tests | Tech Lead |
| Resolved 2026-11-28: the local agent offers a handoff command and a pickup capability; what stays on the local branch is checked in the acceptance run (ADR-0009 note) | Low | Transcript fallback stays for a failed handoff | Tech Lead |
| Resolved 2026-11-28: no Dodaios tools in this version; local Devin could take them per session later, Devin Cloud cannot | Low | Later feature | Tech Lead |

**Accepted debt (acceptable in v1, plan to fix later):**
- No Devin API key path: cloud management needs the Devin CLI (owner's choice).
- No spend estimate: Dodaios shows what Devin reports and nothing more.
- A cloud relay that ended with Dodaios is not reconnected in the background at start-up; the thread warns on reopen and reconnects with the next message (spec AC-16b, ADR-0006).

## 12. Glossary

The canonical glossary is [CONTEXT.md](./CONTEXT.md). Technical terms used only in this document:

| Term | Meaning |
|---|---|
| ACP | Agent Client Protocol: JSON-RPC 2.0 over a child process' stdio, spoken by `devin acp` |
| Cloud relay | The `devin acp --cloud` process that carries ACP to a Devin cloud session |
| Cloud watcher | The parked-work owner of a cloud relay after its turn ended quiet |
| Turn container | The process container (Job Object, process group) that holds one turn's processes |
| Settings digest | A hash of a project folder's own Devin settings files, the key of folder trust |
