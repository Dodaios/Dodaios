---
title: "Safety and Approvals"
slug: safety-and-approvals
summary: "Learn why some actions run immediately, some require confirmation, and some are blocked before they can affect your computer or accounts."
section: "Privacy, safety, and support"
section_order: 6
order: 4
diataxis: explanation
status: active
owner: maintainers
last_reviewed: 2026-12-28
phase: "-"
audience: end-user
tags: [safety, approvals, risk-tiers, permissions, computer-use, automation]
related: [computer-use, tasks-and-reminders, skills, privacy-and-local-data]
---

Dodaios routes supported model-initiated tool calls through one safety gate
before they can act on your computer or a connected account. The gate lets a
call run, pauses it for a clear yes or no, or refuses it. A tool path around
this gate is a product defect.

This is a gate around **Dodaios tool calls**. It is not a sandbox, an undo
system, or a replacement for operating-system permissions and service access. A
button you select, a command you run yourself, or a provider can ask in its own way.

## Understand the Four Decisions

Dodaios evaluates the proposed tool together with its arguments, so one tool can
have different levels for reading and writing.

| Decision | What happens | What to remember |
|---|---|---|
| **Safe** | The call runs without asking first; captured action records identify it as safe | Safe means low-friction, not private, reversible, or guaranteed to succeed |
| **Monitor** | The call runs without asking first; captured action records identify it for review | Monitor is an audit level, not a preview or pause |
| **Ask** | The exact call pauses until you answer, unless the permission mode in use lets it run; no answer becomes a denial after 10 minutes on a chat card and after about 60 seconds elsewhere | Review the destination and arguments before approving |
| **Block** | The call is refused before the tool runs | Approval cannot override a block |

Dodaios checks the proposed tool and arguments in this order: deny rule and
dark-web addresses, allow rule, then the tool's own level. It then runs,
pauses, or blocks the call.

A matching deny rule always wins. A matching allow rule is standing authority:
it changes the matching call to **safe**, even when the tool would normally
ask. It never covers moving money, passwords and keys, deleting for good, a
first message to someone new, or a command that erases a disk or your home
folder. Keep allow patterns narrow; a broad wildcard can silently remove
confirmation from many different arguments. The app has no screen for these
advanced allow and deny patterns; rules you create with **Always allow** on an
approval card are listed under **Settings > Trust and privacy > Without
asking**, each with **Revoke**.

## Bypass Permissions in a Chat

A chat's permission pill sets how much the assistant may do without asking.
A new chat starts in **Ask before acting**; up to version 7.4.0 it started in
**Bypass permissions**, and an existing chat keeps its mode.

**Bypass permissions** (on a coding agent: its top rung, such as Claude Code's
Bypass permissions or Codex's Full access) means nothing asks: every tool call
runs, including a payment, a phone call, a first message to someone new, a
credential, a delete with no undo, an admin operation, an install, and the
assistant's own "always ask" rules. Only a **block** still stops a call, and the
outbound check still refuses an email that seems to carry a secret. What is
yours alone in the app stays refused to the assistant.

Bypass covers only work you start or set up: what a stranger's message or a
webhook starts, and what a chat in Ask hands on, asks. Only you switch it on; that
also answers the chat's open cards, except a plan. A switch counts at once, for a
coding agent's own tools from the next turn. A team agent's chat takes a new mode
only between two turns, so its open card waits for you.

A coding agent your assistant starts runs in the default mode of that coding agent,
whatever mode the chat is in: the one you set in its own settings, such as
`permissions.defaultMode` in Claude Code's `settings.json`. With nothing set,
Claude Code starts in Auto. You can change the mode in the thread.

In **Ask before acting** and **Auto-accept edits**, a consequential call shows
an approval card in the chat: the app's logo, the action in plain words ("Send
this email?"), exactly what will be sent or run, and **Allow once**, **Always
allow** and **Deny**. Money, credentials, deleting for good and the first
message to someone always ask in these modes. **Plan** reads and plans but
changes nothing.

In a Claude Code thread, **Always allow** covers that kind of command until the
turn ends, also as part of a longer line; what always asks still shows its card.
In your next message the same line, or the command by itself, needs no new card,
but a new combined line asks once more. A thread in the cloud, or an older Claude
Code, asks for each new combined line. Reading files in the project, stored keys
included, follows Claude Code's own rules until you choose Always allow.

### Set the Default for Other Work

Voice, scheduled work, and missions have no permission pill. Open
**Settings > Trust and privacy > Without asking** and choose the mode for
**App actions** under **Permission modes**: **Bypass**, the default, where
nothing asks, or **Ask**. There, money, credentials, deleting for good, and a
first message to someone need a clear yes, unless your words named the exact
path to delete. Admin operations and phone calls always do. **Confirm reversible
changes too** adds mail, calendar, and Drive changes.

## Review an Approval

One approval authorizes one paused tool call. It does not authorize the rest of
a mission, future calls to the same service, or rewritten arguments. A pending
card does not survive a restart of the app; what a routine left waiting does.

Before you approve, check:

- **Action:** Is this the tool you expected Dodaios to use?
- **Target:** Is the account, person, file, application, or service correct?
- **Arguments:** Do the details match what you requested?
- **Effect:** Could this send, publish, delete, buy, call, or expose data?

Approval previews mask common credential shapes and can be shortened, which can
hide detail you need. Deny the call when the preview is incomplete or unclear.

### Voice Calls

When a voice action needs your approval, Dodaios asks a short yes-or-no
question. A clear **yes** runs the stored action once. A clear **no** drops it,
and so does closing the call.

A call has no visible countdown for a pending action. It keeps the action until
you clearly answer or close the call; changing the subject is not a reliable
denial. After anything but a yes, Dodaios asks again before a yes runs it. A yes
counts after one to three seconds; what you add meanwhile belongs to it. When you
no longer remember the exact action, say no and start again.

### Dodaios-Agent Missions

A Dodaios-Agent receives a short-lived grant for selected connected tools, not
the saved credential or a reusable approval. Recursive mission tools, Skill
execution, secret and configuration tools, host shells, and live desktop
controls are not included. A call that needs a person can pause with the tool
name, worker, risk level, reason, a redacted argument preview, and an expiry
time.

In the app and spoken updates, the worker name follows your assistant's name,
such as **Nova-Agent**, or **Assistant-Agent** without one. This page uses **Dodaios-Agent** for the internal system.

> [!warning]
> The app has no screen for deciding a paused mission call, and the toast that
> reports one has no decision button. Use the CLI commands below or let the
> request expire. Do not broaden an allow rule just to continue the mission.

Take the identifiers from the toast or the first command:

```bash
dodaios missions tool-approvals MISSION_ID
dodaios missions deny-tool MISSION_ID TRACE_ID --reason user_denied
dodaios missions approve-tool MISSION_ID TRACE_ID --yes
```

The list command shows only live requests. A decision removes that request and
resumes only the matching call; a wrong mission, unknown trace, or expired
request is rejected as not found. The approve command requires `--yes`. A direct
API client has no such gate and must ask for its own confirmation first.

## Know What Approval Does Not Cover

Approving means **try this exact call now**. It does not:

- grant microphone, screen, keyboard, file, or accessibility access;
- connect an account or create a missing credential;
- expand the scopes allowed by Google, GitHub, an MCP server, or another
  service;
- verify that a model understood your intent beyond the displayed call;
- guarantee success, prevent a provider charge, or undo a completed effect;
- approve a later step in a workflow, Skill, task, or mission;
- make information sent to a remote service local or private.

Operating-system prompts, browser consent, account scopes, in-app destructive
buttons, and the CLI's `--yes` gate are separate controls.

## Standing Authority and Automation

### Tasks

A routine of your assistant runs in its own chat with that assistant's current
instructions and permission mode. Creating a routine never adds a permission, and
one set up in a chat never does more unasked than that chat may. Nobody watches a
run, so outside Bypass only what can be taken back happens on its own: a send, a
delete, a change to an existing entry, or a command that is more than a look waits
for your yes, unless a rule you saved covers it.

A task created through the CLI or the API can carry plugin grants. A grant set
to `write` or `full` is pre-authorization for that plugin during the task's own
run: matching ask-level calls are approved automatically without waking you. A
`read` grant gives no such approval, and no grant covers money, credentials,
deleting for good, or a first message to someone; only Bypass runs those. Review the prompt, schedule,
and grants together before creating the task. To narrow a grant, cancel the
task and create it again.

Cancelling a task prevents later scheduled work. It does not reliably interrupt
a Computer Use loop that is already controlling the desktop.

### Skills and Workflows

A Skill is guidance, not a permission. Outside Bypass, AI-generated Skills
remain drafts until you review and promote them. The tools a Skill asks Dodaios
to call keep their normal safety decisions. Scheduled Skill steps use the
Skill's declared policy and, outside Bypass, refuse ask-level work when no
approver is present.

Workflows and app commands can also have their own confirmation or hold-to-stop
control. It complements the tool gate and is no evidence that every later
service call will ask again.

### Connections, Plugins, and MCP

Connecting a service does not prove that every method is read-only. Current MCP
and marketplace-plugin tools normally inherit one shared **monitor** default
instead of classifying every method as read versus write. A write-capable method
can therefore run without a prompt in the default setup.

Connect only servers you trust, grant the narrowest account scopes available,
and test on non-critical data first.

### Computer Use

Computer Use is a monitored live-desktop tool, and its mouse and keyboard
steps are mostly safe or monitored. It does **not** ask before every click or
keystroke. Screen, accessibility, and input permissions plus foreground-window
checks are additional boundaries. Login, password, two-factor, CAPTCHA, and
operating-system elevation screens are handed to you. Still watch the run and
avoid sensitive screens.

To stop a running mission, open it under **Nodes** and keep **Hold to abort**
pressed until its ring completes. For a live voice or Computer Use turn, use
the app's hang-up control. If you talk to Dodaios through a connected chat
channel such as Telegram, a message that says only `stop` halts all work, and
`resume` lets it continue. If desktop control continues or the UI is
unresponsive, close Dodaios. Stopping prevents later steps; it cannot reverse
a click, message, command, or upload that already completed.

## How It Fits Together

A successful action passes several independent boundaries:

1. **Capability:** a Skill, workflow, Brain, or Dodaios-Agent chooses an
   available tool.
2. **Permission:** the operating system allows the app to reach the required
   microphone, screen, input, or file boundary. See [App
   Permissions](permissions).
3. **Connection:** Dodaios can retrieve the required credential and the service
   account has enough scope. See [Credentials and
   Secrets](credentials-and-secrets).
4. **Safety:** deny and allow rules plus the tool's risk level decide whether
   the exact call runs, waits, or stops.
5. **Execution:** the computer or remote service accepts the request and may
   apply its own prompts, limits, and charges.
6. **Review:** every tool action appears under **Settings > Trust and
   privacy > Activity log** with who started it, how it was approved, and how
   it ended. The log is read-only and can be exported as CSV or JSON; it cannot
   undo an action.

This is why a connected email account can still produce a denied send, and an
approved desktop action can fail when the operating system blocks input.

## Check That It Works

Use harmless checks rather than creating a real side effect:

1. Start a voice session and ask for a simple web search. Open **Settings >
   Trust and privacy > Activity log** and check that the call is listed with
   **Automatic (by risk level)** and **Done**.
2. Ask Computer Use to open a calculator. Expect monitored work without an
   approval for every step. Watch the desktop and stop it if it leaves the task.
3. During a normal voice request that naturally needs approval, listen to the
   question and answer **no**. Confirm that no message, call, or other external
   effect occurred. Do not create a real send or purchase as a test.
4. If you maintain a scheduled task, inspect it with `dodaios tasks get
   TASK_ID`. Confirm that every `write` or `full` grant is intentional and that
   read-only tasks use `read`.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| An action ran without asking | The chat or **App actions** is on Bypass, the call was safe or monitor, or a standing allow rule matched | Check the **Activity log** and the rules under **Settings > Trust and privacy**, then choose a stricter mode |
| An approval shows **Expired** | Nobody answered in time, and nothing ran | Ask again and check the target on the new card; never approve a stale description from memory |
| A mission toast says approval is needed, but no approval screen is visible | The app has no screen for mission approvals | Use `dodaios missions tool-approvals MISSION_ID`, then deny it or approve the exact trace with `--yes`; otherwise let it expire |
| A task sent or posted without asking | Its `write` or `full` plugin grant pre-authorized matching work | Cancel the task, then recreate it with `read` or no plugin grant |
| Computer Use starts immediately | Its outer tool and most desktop steps are monitored or safe | Watch the run; use hang-up or stop when it leaves the requested scope |
| Approval succeeded, but the action failed | A permission, credential, account scope, network, service limit, or target state blocked execution | Fix the failing boundary; approval is not a success guarantee |
| Stop was accepted, but an effect remains | The effect completed before cancellation reached the next checkpoint | Repair or reverse it at the destination when possible, then review the run history |

## Next Steps

- Read [Computer Use](computer-use) before allowing live mouse and keyboard
  control.
- Review [Tasks and Reminders](tasks-and-reminders) before letting an agent's
  routine act unattended.
- Use [Skills](skills) to understand drafts and activation.
- Read [Privacy and Local Data](privacy-and-local-data) to understand what an
  approved local or remote action may store or send.
