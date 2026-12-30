---
title: "Dodaios-Agents"
slug: jarvis-agents
summary: "Learn when Dodaios delegates longer work, how missions and workers fit together, and how to follow progress and results."
section: "Extend and automate"
section_order: 5
order: 1
diataxis: explanation
status: active
owner: maintainers
last_reviewed: 2026-12-28
phase: "-"
audience: end-user
tags: [jarvis-agents, missions, workers, outputs, safety, automation]
related: [tasks-and-reminders, outputs-and-files, skills, safety-and-approvals]
---

Dodaios-Agents is the internal name for the background mission system. In
spoken and written updates, the visible name follows your assistant name. For
example, an assistant named Nova reports on a **Nova-Agent**. If no assistant
name is available, the app uses **Assistant-Agent**.

The app no longer has a separate Agents page with named agents or a live
operations board. You start a mission in the conversation and follow it under
**Nodes**. Coding work in your own projects belongs in the
[Agentic IDE](agentic-ide) instead.

A mission is a saved background job. It records your request, its progress,
review result, final status, and any retained files. Agents start only when you
explicitly ask for one. Quick questions and ordinary actions stay in the main
conversation.

## Before You Start

- Open **Settings > API Keys** and select the **Agents** tab. Turn on at least
  one provider your agents may use, with a supported subscription login or an
  API key. Enter credentials only in the protected fields in this view, never
  in chat, voice, a mission request, or an output file.
- Decide what happens when a subscription runs out. By default a mission waits
  until a subscription has room again. **Continue on API keys when
  subscriptions run out**, on the same tab, lets it continue on your own API
  key within a fixed cost limit.
- A provider switch is used by the next mission. Work already running keeps the
  worker it started with.
- Install Git. Source-code work also needs a usable source checkout. A
  standalone report or file can run in a new, empty Git workspace, so it does
  not require a Dodaios source checkout.
- Connect an external service before requesting work that needs it. A
  connection does not give every mission unrestricted access to that service.

## Start and Follow a Mission

1. **Ask explicitly in Chats or by voice.** Name the deliverable and how you
   will judge it. For example: "Start a background agent and create a Markdown
   report with three options, sources, and a recommendation."

2. **Wait for the handoff message.** Dodaios confirms that the agent has taken
   the task. The mission then runs separately, so you can continue the main
   conversation.

3. **Open Nodes from the sidebar.** Every run is listed there with its
   status, such as **Running**, **Succeeded**, **Failed**, or **Cancelled**. Open
   a run for its summary, files, and run map under **Preview**, **Files**, and
   **Run**.

4. **Collect the retained results.** Nodes keeps the run and its files until
   mission cleanup removes directories older than the retention period, which
   is 14 days by default. Approved deliverables are also copied to a user-facing
   folder when possible: `Dodaios-Outputs` under Downloads on Windows, or
   `~/dodaios-outputs` on macOS and Linux (existing `Jarvis-Outputs` /
   `~/jarvis-outputs` folders stay in use).

5. **Stop or run the request again from the run.** Keep **Hold to abort**
   pressed on a running mission to cancel it and its worker processes.
   **Continue** appears on a cancelled run, while **Restart** appears on a failed
   one. Both actions create a new mission linked to the old one and reuse the
   saved prompt. They do not resume the old process or workspace. The old
   attempt remains as an audit record until cleanup.

The same information is available with `dodaios missions list` and
`dodaios missions show <mission-id>`.

## What Happens During the Work

| Stage | What Dodaios does | What you can observe |
|---|---|---|
| **Handoff** | Saves the request as a mission and releases the conversation | A handoff message and a **Running** entry under Nodes |
| **Plan** | Splits the request into one to five bounded steps | The mission stays running |
| **Isolated work** | Gives each step its own Git workspace and selected capabilities | The run map under **Run** |
| **Review** | Checks evidence against the request and can ask the worker for a correction | The entry stays **Running** during another attempt |
| **Finish** | Approves the result or records a failure, timeout, or cancellation | A final status and the files |

Repository work uses a registered Git worktree. Standalone artifact work uses
an empty Git workspace. Both are removed after their files and evidence have
been archived. Worker subprocess trees are contained on Windows, macOS, and
Linux, and cancellation closes that containment. File and research missions can
run on a headless server; desktop-only actions still need a graphical session.

Each step gets at most three worker and reviewer iterations. A review that
still does not approve the result at that point fails the mission. Genuine
partial files are retained and may appear as **Needs review**.
Timeouts also fail honestly. If a timed-out worker left useful files, the
reviewer can still assess them; without useful output, Dodaios can retry within
the remaining iterations.

The selected worker provider is the first choice. Before a new attempt, Dodaios
checks whether that provider is usable and can move to another connected
subscription after authentication, quota, or availability failures. When no
subscription has room, the mission shows **waiting for capacity** and asks
whether to wait, cancel, or approve paid API use for this one mission. With API
keys only, it can cross to another configured provider family. The reviewer
also needs a reachable compatible provider. If no suitable worker or reviewer
is available, the mission does not report success.

Missions can queue, and worker, review, budget, or safety limits can end a run
earlier.

### Tools, Connections, and Permissions

An agent receives a short-lived, mission-specific capability grant. Eligible
read-only lookup tools, selected app commands, and tools from connected services
can be offered through the main Dodaios process. Tool objects and credentials
stay with that supervisor. They are not copied into the worker prompt.

Every connected action still passes the normal safety policy. Safe actions can
run, monitored actions are recorded, and blocked actions remain blocked. An
action that needs your decision pauses for one exact answer and expires if it
is not answered; in Bypass, the mode background work starts in, nothing pauses.
Agents cannot start another agent, run a skill recursively,
read credentials, or change protected configuration through the worker grant.

> [!note] The app has no screen for approving a paused mission call. Use
> `dodaios missions tool-approvals <mission-id>` as described in
> [Safety and Approvals](safety-and-approvals), or, outside Bypass, avoid
> unattended missions that depend on such an action. Ask for a read-only or local
> draft, then perform the external action yourself.

## How It Fits Together

1. **Chats or voice starts the mission.** You must explicitly ask for a
   background agent. Dodaios saves the request and returns the handoff message.
2. **A skill can provide repeatable instructions.** A skill configured for
   mission execution can start the same isolated and reviewed workflow. Read
   [Skills](skills) before enabling generated or mission-based skills.
3. **Connections provide selected tools.** The supervisor exposes only the
   mission's allowed capabilities and keeps safety checks outside the worker.
4. **The reviewer checks the evidence.** A confident worker summary does not
   override missing files, failed tools, or a rejected review.
5. **Nodes retains the result.** Use [Nodes and Files](outputs-and-files)
   to preview files, cancel active work, or create a linked continuation or
   restart.
6. **Routines can follow up.** A routine of your assistant can run on a
   schedule or when something happens. A routine runs in the assistant's own
   chat; it does not gain a mission workspace or review loop. Read
   [Tasks and Reminders](tasks-and-reminders) before relying on routines.

## Check That It Works

1. In **Settings > API Keys**, open the **Agents** tab and confirm that at least
   one provider is on.
2. In your assistant's chat, explicitly ask a background agent to create a
   Markdown file with a one-sentence introduction and a three-item,
   non-sensitive checklist.
3. Open **Nodes** and confirm that one matching entry appears as **Running**,
   then reaches **Succeeded**.
4. Open the entry and confirm that the Markdown file can be previewed.

This verifies dispatch, review, archive creation, and file preview. A spoken
completion message is useful, but it is not the file record.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| Dodaios answers directly and no mission appears | The request did not explicitly ask for an agent | Ask for a background agent and name a concrete deliverable |
| A mission shows **waiting for capacity** | Every connected subscription is used up or signed out, and paid API use is off | Wait, approve paid use for this mission, or reconnect a provider under **Settings > API Keys > Agents** |
| A finished run is missing | Mission cleanup removed it after the retention period | Look in the `Dodaios-Outputs` or `~/dodaios-outputs` folder for the copied deliverable |
| A mission stays **Running** for a long time | It can be queued, working, under review, correcting a draft, or waiting on a provider | Open the run under **Nodes**; use **Hold to abort** if you no longer want it |
| A mission fails before useful work appears | Git, a required source checkout, the selected worker, or the reviewer was unavailable; a tool may also have needed an approval nobody gave | Read the recorded reason, fix that prerequisite, then use **Restart** or request a read-only or local result |

For repeated startup, provider, or connection failures, follow
[Troubleshooting](troubleshooting).

## Next Steps

- Read [Nodes and Files](outputs-and-files) to preview retained deliverables
  and understand where copied files are stored.
- Read [Skills](skills) to turn repeatable instructions into a reviewed
  background mission.
- Read [Tasks and Reminders](tasks-and-reminders) to give your assistant
  scheduled work.
- Review [Safety and Approvals](safety-and-approvals) before a mission uses a
  connected service or changes anything outside its isolated files.
