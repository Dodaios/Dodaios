---
title: "Self-Improvement and the Learning Book"
slug: self-improvement
summary: "See what your assistant learned, built, and changed in itself, how each change was proven, and how to take it back or stop it."
section: "Extend and automate"
section_order: 5
order: 13
diataxis: explanation
status: active
owner: maintainers
last_reviewed: 2026-12-30
phase: "-"
audience: end-user
tags: [self-improvement, learning, automation, undo, privacy]
related: [wiki-and-memory, ideas-and-implementation, skills, privacy-and-local-data]
---

Your assistant learns while you use it. It remembers what you tell it, builds small
helpers for things you ask for again and again, and tunes how it works. None of
this waits for your approval. Instead, everything is listed, and you can take
changes back or stop the learning.

No model is trained on your data. What changes are memories, helpers, and settings
on your computer.

Three pages show this:

| Page | The question it answers |
|---|---|
| **Learning book** | What did it learn and change, across all places it learns in? |
| **Built for you** | Which helpers did it build for me, and why? |
| **Self-improvement** | Does it work better than when it was shipped, and what proved that? |

Press **Ctrl+Space** (**Option+Space** on a Mac), type a page's name, and press
**Enter** to open it.

## Read the Learning Book

The Learning book collects entries from four places: your assistant's memory,
Built for you, Self-improvement, and
[Ideas & Implementation](ideas-and-implementation). The buttons under the title
show one of them alone.

- **Changed** lists what now works differently, such as a new skill or a tuned
  setting.
- **Learned** lists what it knows now, such as a memory or a lesson from a coding
  project. A lesson the coding agents no longer get, because the work it was given
  to went worse than without it, reads archived.

Select an entry to see where it came from, what it was expected to do, and what
has been seen so far. "Not measured" means exactly that. Where the entry allows it,
**Take back** and **Lock** are at the bottom.

The button at the right of the title, **Where it learns**, shows the state of all
four places, with **Pause**, **Stop**, or **Resume** beside each one that is set
up.

## Use the Helpers It Builds

**Built for you** starts from repetition. When you ask for the same thing on three
different days within four weeks, it becomes a candidate. The same daily or weekly
habit, a correction you had to repeat, and a request that keeps failing count too.
Only your own requests count, never a web page or another agent.

1. **It notices.** The **Noticed** list shows repeated requests and how many days
   are still missing.
2. **It builds the smallest helper that fits**: a memory, a [skill](skills), or a
   routine, which is a task on a schedule. The helper is checked before it goes
   live. A routine it builds only looks things up and reports: it changes nothing,
   sends nothing, and does not use connected MCP servers. For more, set up a routine
   yourself.
3. **Your use decides.** A new helper is on trial for 14 days or 10 uses,
   whichever comes first. It is kept if you used it at least twice and accepted it
   more often than you corrected it. Otherwise it is archived, not deleted. A kept
   helper you do not use for 30 days is archived too.

During the first seven days nothing is built; your assistant only takes notes. After
that it opens at most three helpers a day and keeps at most five on trial.

Select a helper to read why it exists, how it was checked, what it made, how often
it was used, and what it cost. **Undo** removes it with one click. After you have
undone helpers for the same need twice, your assistant stops trying.

> [!note] Agents and code changes are also named on this page. Separate named
> agents are no longer part of the app, and new code changes are not started here.
> Work in your projects belongs to
> [Ideas & Implementation](ideas-and-implementation).

## Follow the Measurements

**Self-improvement** is about your assistant itself. While you are away, it runs a
learning round:

1. **Practise.** It tries other values for its settings, such as how many memories
   one message may bring up, on test tasks built from your own memory, messages,
   and past coding work.
2. **Decide.** A change goes in only when it proves itself on tasks it was not
   practised on.
3. **Keep checking.** Later rounds test each change again on other tasks and take
   back what no longer helps.

The page compares your assistant as it is now with how it was shipped, for memory,
its first move, and its briefs to coding agents. The number is the difference in
solved tasks out of 100, always with the range the true value lies in. If that
range includes zero, the page says **not certain yet**. Until there are enough
tasks, it says that nothing is measured.

**What I changed in myself** lists three kinds of change:

- values it tuned and proved on tasks;
- how it steers coding agents, tried on half of your requests and compared with
  the other half;
- notes it wrote for itself after a tool failed and a later attempt worked. These
  are in effect but not measured yet.

**In daily use** counts how many of your requests went through without a correction,
a repeat, or a stop. It shows what happened, not what caused it.

**Folio's own rules** appears once [Ideas & Implementation](ideas-and-implementation)
has learned something about how it picks its next build. About once a day it may
propose one changed number or order, such as how often every kind of work is tried
first. The change goes in only when, replayed on the builds that were drawn by lot,
it would have started more builds that merged unchanged than the rules as shipped
and than the rules in effect. It is kept after a trial only when it still does
better, and then checked again every day by what it adds: it is taken back when
the rules without it do clearly better, or when the gain it was let in for is
gone. The first row compares the rules in
effect with the rules as shipped, in counts, and says **not certain yet** while the
range includes zero. Below it each changed value is listed, the newest first, and
only there. Select one to take it back or lock it. While Ideas & Implementation is
not running, the section says so and measures nothing.

## What Runs, When, and What It Costs

- **Building helpers** happens in quiet moments while the app runs. Counting your
  requests uses no model. Deciding on a helper does.
- **A learning round** starts when you have been away from the computer for 15
  minutes, usually at most once in 20 hours, at any time of day.
- **After you close the window**, a small background service keeps learning rounds
  and routines going. **Quit and stop background agents** in the tray menu ends it.
- **Billing:** both use a subscription you are signed in to, or a local model.
  They never use a key that is billed per use. Without either, they wait. A new
  routine also waits when none of these models can ask you for approval.
- **Your plan:** in a learning round, no call starts while a usage window of your
  plan is 80 percent full, and one round uses at most 20 percent of a window. When
  the usage cannot be read, fixed limits on the number of calls apply.

The bottom of the **Self-improvement** page shows these limits and what the last
round used.

## What It May Change, and What Stays Yours

Your assistant may change its memories and notes, the helpers it built, and a fixed
set of its own settings. It cannot change its safety rules, your credentials, the
tests that judge it, or your locks. It does not send messages, emails, or posts to
get helpers built or settings tuned.

You keep three controls. Only you can lock and unlock.

| Control | Where | What it does |
|---|---|---|
| **Undo** or **Take back** | A helper or a change | Removes the helper, or restores the exact earlier value |
| **Lock** | A setting or steering rule under **Self-improvement** or in the Learning book | Your assistant neither changes it nor takes it back; you still can |
| **Pause** or **Stop** | See the next section | Halts one place it learns in, without removing what it learned |

## Pause or Switch It Off

- **Built for you:** open the status menu at the top right and choose **Pause
  building**. Nothing new is noticed or built. Your helpers keep working.
- **Self-improvement:** select **Stop**. Nothing is tried, measured, or changed until
  you select **Resume**.
- **Memory:** choose **Pause learning** in Memory, for an hour, until tomorrow, or
  until you turn it back on.
- **Ideas & Implementation:** select **Pause everything** on its own page.

There is no single switch for all four, but **Where it learns** in the Learning book
lists them side by side. **Stop all agents** in the status menu of Built for you is
an emergency stop. It halts running chats, missions, and routines as well, and it
pauses building. **Release** lifts the stop; resume building separately.

Stopping does not undo anything. Use **Undo** or **Take back** for changes you do not
want to keep.

## How It Fits Together

1. Your messages and spoken requests are the starting point. Your assistant counts
   them on your computer.
2. [Memory](wiki-and-memory) keeps what you said. Learning rounds test how well the
   right memory comes up. When you forget a memory, the test tasks about it are
   erased.
3. A helper that is a skill also appears under [Skills](skills), with a badge that
   names your assistant as its builder.
4. Test tasks go only to the provider your assistant already answers on. Memories
   marked sensitive are never sent. See
   [Privacy and Local Data](privacy-and-local-data).
5. Without a subscription or a local model, counting continues and everything else
   waits.

## Check That It Works

1. Open the **Learning book** and select the button at the right of the title.
2. Confirm that each place shows a state, such as **Running** or **Paused**.
3. Open **Self-improvement**. The line under the title says when the last round was
   and when the next one may come.

On a new installation, empty lists are normal for the first week.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| **Nothing is measured yet** | There are too few test tasks from your own work | Keep using your assistant; rounds build tasks while you are away |
| No round ever runs | You are never away for 15 minutes with the app or its background service running, or learning is stopped | Leave the app open during a break, and check that **Self-improvement** does not say **Stopped** |
| **No model could be asked, so no tasks were built.** | No subscription or local model was free | Check the sign-in under **Settings > API Keys** |
| A helper is not useful | It is still on trial | Select **Undo**, or ignore it and let the trial end |
| A repeated request never becomes a helper | A skill already does it, you undid it before, or there is nothing worth building | Read the state beside the request under **Noticed** |

## Next Steps

- Read [Memory](wiki-and-memory) to correct or forget what your assistant knows.
- Read [Ideas & Implementation](ideas-and-implementation) for the work it proposes in
  your projects.
- Read [Skills](skills) to write a helper yourself instead of waiting for one.
- Read [Privacy and Local Data](privacy-and-local-data) for what leaves your
  computer.
