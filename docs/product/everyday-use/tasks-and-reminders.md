---
title: "Tasks and Reminders"
slug: tasks-and-reminders
summary: "Set reminders and schedule recurring or one-off work as routines, then review, pause or delete them."
section: "Everyday use"
section_order: 2
order: 3
diataxis: howto
status: active
owner: maintainers
last_reviewed: 2026-12-28
phase: "-"
audience: end-user
tags: [tasks, reminders, scheduling, recurring, routines, agents]
related: [jarvis-agents, workflows-and-commands, safety-and-approvals]
---

Scheduled work lives with your assistant. A **reminder** tells you something at a
time you choose. A **routine** is a saved job that runs on a schedule or when
something happens. There is no separate schedules page: you set both up in the
conversation.

## Before You Start

- Connect the services the job needs. A routine never grants extra plugin
  permissions.
- Keep the app running when work is due. A routine more than half an hour late,
  because the app was closed, is skipped, not caught up hours later.

> [!warning] Never put credentials, recovery codes, or private keys in a
> routine's title or instruction.

## Set a Reminder

Say or type it, for example "remind me Friday at 9 about the taxes". At that time
the reminder appears in the conversation and as a desktop notification. You can
also list, snooze, or finish reminders by asking.

## Add a Routine

1. Ask your assistant, for example "every weekday at 8, check my inbox and
   summarize what needs an answer".
2. If a service is not connected, use the connection card it shows.
3. Your assistant saves the routine and tells you when it runs next.

Give a complete instruction: what to look at, what to do, and what the result
should be. Say so if you only want to hear about real changes.

## Review, Pause, and Delete

1. In the assistant's panel beside the conversation, choose **Activity**. The
   button at the right end of the top bar shows or hides the panel.
2. Under **Routines**, use the switch to pause or resume a routine.
3. Select a routine to see its schedule and **Execution history**, change its
   instruction or model, start a **Test run**, or **Delete** it.

Chat and voice can list routines ("show me my tasks") and cancel one after a
confirmation, which Bypass skips.

## How It Fits Together

1. A routine is saved with its instruction and its trigger.
2. The local scheduler watches the time or event. At the trigger it starts one
   run.
3. Permissions decide which tools the run may use, and safety checks classify
   every tool call. Nobody watches a run, so a send, a delete, or a change to an
   existing entry waits for your yes in the conversation, unless a rule you saved
   covers it.
4. The result arrives in the conversation. A run that failed or was skipped is in
   the routine's execution history.

Routine records stay on this device. The model provider and any connected
service receive the prompt and the data the run needs.

## Check That It Works

1. Ask for a routine with a harmless instruction, such as "every day at 9, reply
   with the words Routine check complete".
2. Open it in the assistant's panel and choose **Test run**.
3. Confirm the run shows the requested text, then delete the routine.

## Troubleshooting

| What you see | Likely cause | What to do |
|---|---|---|
| A routine did not run at its time | The app was closed at that moment | Keep the app open; the next slot runs normally |
| A run failed | The model or a needed service was unavailable | Open the run, read the error, then fix the connection or the routine's model |
| A routine is paused although you did not pause it | Nobody opened its results for a while | Resume it with its switch |

## Next Steps

- Read [Agents and Background Work](jarvis-agents) for longer delegated work.
- Use [Workflows and App Commands](workflows-and-commands) for reusable
  multi-step automation.
- Review [Safety and Approvals](safety-and-approvals) before letting a routine
  make external changes unattended.
