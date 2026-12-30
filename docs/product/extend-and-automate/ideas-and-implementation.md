---
title: "Ideas & Implementation"
slug: ideas-and-implementation
summary: "Let your assistant propose work in your coding projects, build what you allow, and hand you a checked result to merge."
section: "Extend and automate"
section_order: 5
order: 12
diataxis: howto
status: active
owner: maintainers
last_reviewed: 2026-12-30
phase: "-"
audience: end-user
tags: [ideas, proposals, coding-agents, pull-requests, automation]
related: [agentic-ide, self-improvement, safety-and-approvals, plugins]
---

Ideas & Implementation looks after the coding projects you work on. Your
assistant reads a project, proposes work, and has a coding agent build what you
allow. The result is checked and waits for you before it is merged.

You decide for each project how far this goes. Every project starts in the most
careful mode: nothing is built until you approve it. You do not need to read
code to use the page, but someone should be able to judge the result.

## Before You Start

- Open your project folders in the [Agentic IDE](agentic-ide). Only those
  projects appear here, and a project must be a Git repository with at least one
  commit.
- Sign in to a coding agent with a subscription. The page builds with Claude
  Code or Codex on their plan login. It never starts a build on an API key that
  is billed per use.
- Connect GitHub under **Plugins** if you want pull requests. A pull request is a
  change on GitHub that waits to be reviewed and merged. Without GitHub the work
  stays on a branch, a separate line of changes, on your computer.

## Choose Your Projects

1. Press **Ctrl+Space** (**Option+Space** on a Mac), type `Ideas`, and press
   **Enter**. The first visit asks **Which projects shall I look after?**
2. Check the switches. Projects you worked in during the last 14 days are on
   already. The line under each name shows the commits and agent threads this is
   based on.
3. Select **Look after these projects**. Nothing is read or built before this
   click.

Your assistant starts reading within a few minutes. Later, **Projects** at the top
of the page opens the same list. A project you switched by hand has a link such as
**Let Nova decide**, with your assistant's name, to go back to the automatic
choice.

## Decide How Far It May Go

Each project has its own tab. The switch at its right end sets the mode:

| Mode | What starts work | Where it ends |
|---|---|---|
| **Proposals wait** | You approve each proposal | A pull request or a local branch for your review |
| **Up to a pull request** | Your assistant, by itself | The same: nothing is merged before you approve it |
| **All the way to main** | Your assistant, by itself | Merged by itself once the checks pass |

Main is the project's default branch, the version everyone builds on.

Some proposals wait for you in every mode: your own ideas, ideas from team
messages, large changes, and work above the project's level. The same goes for a
project without a test command, until one is set up. For up to 14 days your
assistant also starts nothing by itself from a source of ideas whose last three
were turned down, or of a kind of work whose last six builds were not merged
unchanged; you can still approve them.

When your assistant starts work by itself, one start in five is drawn by lot, so
that no kind of work is left out for good. Otherwise it takes first what counts
toward one of its open goals for the project, then the kind of work it learns
the most from: one it has hardly tried, one it is losing ground on, mastered
work it has not built for 12 days, then work it is still learning. The first
line of the build's journal says why it was chosen. For each project it also
keeps its last 500 such choices on this computer, with what it could have
started instead and how the build ended. They hold no titles or prompts. About
once a day your assistant may try one changed number or order of how it
chooses against them: the change goes in only when, on the builds drawn by lot,
it would have started more builds that merged unchanged than the way it
shipped with and than the way it chooses now. It is kept after a trial only when
it still does better, and then checked again every day by what it adds: it is
taken back when choosing without it does clearly better, or when the gain it was
let in for is gone. Such a change is
listed in [Self-Improvement](self-improvement), where you can take it back or
lock it.

The level, from 1 to 4, shows what your assistant has proven in this project. It
rises when finished work is merged unchanged. Point at the four marks to see the
numbers.

> [!warning] In **All the way to main** a change can reach your default branch
> without you seeing it first. Use it only where automated checks would catch a
> bad change.

## Pick or Write an Idea

Proposals come from open issues, untested files, open notes in the code, and your
assistant's own research, which can include public web sources. With Slack
connected, it also reads recent messages that name the project. At most eight
proposals wait per project.

1. Open a proposal under **Needs you**. It says why the work is worth doing, how
   success is measured, and what speaks against it.
2. Select **Read the order for the coding agent** if you want the exact task.
3. Select **Build it** to approve it, or **Discard** to drop it.

To add your own idea, describe it in the field at the top and press **Enter**. It
waits for **Build it**, and an objection to consider may be added shortly after.
**Look for new work now** asks for a fresh look at the project.

## Follow a Build

One build runs at a time, under **Pull requests**. The coding agent works in its
own copy of the project, so your open files are not touched. Your assistant
answers its questions, sends it back when something is unfinished, checks the
result with tests, and has a critic, a separate model call, compare the change with
the order.

Open the row for the journal, or select **Open the agent's thread** to read every
step. **Stop this work** ends the build, removes its copy and branch, and offers
the proposal again.

A coding agent may also find that a task should not be done. The entry then says
**declined by the agent** in **History**, with the reason.

## Review the Result

Finished work moves to **Needs you**. What you see depends on the project.

**On GitHub**, the row opens the pull request in the side panel of the Agentic
IDE. Read the summary, the code, and the checks there, then merge it. To have
something changed, tell the coding agent in its chat, which opens beside it in the
desktop app. To turn the work down, close the pull request on GitHub.

**On a local branch**, the row opens the review on the page itself:

- **Approve and merge the branch** merges it into your default branch. Commit or
  put away your own open changes first, or the merge is refused.
- **Request changes** sends your words to the coding agent.
- **Reject** deletes the branch after one confirmation.

The prototype of a feature bet is there to be looked at and is never merged: its
review says "A prototype is never merged." instead of offering an approval, and on
GitHub its pull request shows **Never merged**. Your next decision about the bet,
its trial or its end, takes it on, after a fresh look at GitHub (if GitHub does not
answer, nothing moves and you can try again). A prototype merged on GitHub anyway
ends its bet; take the change back in the repository.

A feature bet that names a service (a database, a server, a hosted API) needs a
confirmed charter. The charter can only stop it: a hard limit, or a line of what
the project is not, that names the service or a word of its name ("Never Redis."
stops "Redis server") stops the bet, and stops taking back its removal. The bet
shows the line and the word that stop it, so you can reword the bet or the
charter. No line of the charter allows a service, whatever it says; you do. Your
go allows exactly the services the bet shows beside it, each with the charter's
lines that name it, in every mode. A service added after your first go waits for
your go before the trial.

**History** keeps finished and abandoned work. A row with a pull request opens it
in the side panel; any other row opens its entry. The entry says what a merge
changed, or why the work ended without one, such as a merge that was refused.
**Learned** shows what your assistant counted about its own work: which kinds go
well, which it has mastered or is losing ground on, which kinds of work and
sources of ideas it is resting, and the lessons it gives the next coding agent.

## Answer the Weekly Question

At most once a week, **Needs you** asks about one finished piece of work: a
change that was merged, or a goal your assistant reached, in the last 14 days.
The row reads **Was "..." worth it?**, and the line under it says the kind of
work, or how the goal ended, and when it was asked, such as "Fix · Merged ·
asked 3 hours ago". It never shows while work waits for your review. Nothing is
spoken and no notification is sent.

1. Open the row and select **Worth it** or **Not worth it**.
2. Add a sentence if you like, up to 1,000 characters. It is kept word for word.

A question you leave disappears after 3 days. That counts as no answer, not as
"no". Your answers show as counts, such as "worth it: 2 of 3 answers", in the
detail of a goal or a kind of work under **Learned**. After two "Not worth it"
in a row on one kind of goal, your assistant sets no goal of that kind in that
project for 28 days. **Stop asking** in the question switches it off, and **Ask
again** in the detail of a goal or a kind of work switches it back on.

## Write a Charter

**Charter** at the top of a project holds five short lists: who the project is
for, which jobs it does, what it stands for, its hard limits, and what it is not.
Your assistant drafts them from the project's own files; nothing is in force until
you confirm it. Today the charter is a record for you and your assistant. It does
not filter proposals yet.

## Limits and Costs

- Your assistant starts at most four builds a day per project by itself. What you
  approve does not count.
- Builds and research use your subscriptions, or a local model for the smaller
  steps. They are not billed per use, but they do use up your plan.
- No build starts while a usage window of the plan is 80 percent full or more.
- Research steps aside while you work with the same subscription.
- A failed check on the pull request goes back to the coding agent at most twice.
  After that it waits for you.

## Pause or Switch It Off

- **Pause everything** stops new proposals and new builds until you select
  **Resume**. Work that is already running goes on and can still be merged in **All
  the way to main**; stop it in its own row.
- Switch a project off under **Projects** to end the work there only.
- Set a project back to **Proposals wait** to keep the ideas and approve each
  build yourself.

Only you can switch projects on, change a mode, approve, or resume, and only in
the app's own window. An agent can add an idea or pause the page, not approve its
own work.

## How It Fits Together

1. The [Agentic IDE](agentic-ide) supplies the projects and runs every build as an
   ordinary coding chat you can open.
2. GitHub, connected under [Plugins](plugins), supplies open issues and holds the
   pull requests. When a rule in your repository asks for a review, that rule
   stays in force.
3. The **Learning book** lists the lessons and checks these builds leave behind;
   see [Self-Improvement and the Learning Book](self-improvement).
4. When no subscription is free, builds wait. They do not switch to a paid key.
   [Safety and Approvals](safety-and-approvals) describes the rules for
   everything else your assistant does.

## Check That It Works

1. Open the page and confirm that the line beside the title says **Watching your
   projects**.
2. Leave one project in **Proposals wait** and type a small idea, such as "Add a
   short usage example to the README."
3. Confirm that it appears under **Needs you** with a **Build it** button, and that
   nothing is listed under **Pull requests**.

Select **Build it** if you want to see a whole run, or **Discard** to end the test.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| A project is missing | It was never opened in the Agentic IDE | Open its folder there, then return to **Projects** |
| **Nothing can run here.** | The folder is not a Git repository, or it has no commit yet | Set up Git in the folder and make a first commit |
| An approved proposal does not start | Another build is running, everything is paused, or no coding agent is free on its plan | Wait for the build, select **Resume**, or check the sign-in under **Settings > API Keys > Agents** |
| **Research is waiting for free capacity.** | You or a build are using the same subscription | Nothing to do; it continues by itself |
| A merge is refused | Your repository asks for a review or a passing check, your folder has open changes, nothing has tested the change, or the local branch has commits that the page did not show | Read the reason in the journal and settle that first; look at an untested change and merge it yourself |

## Next Steps

- Read [Agentic IDE](agentic-ide) to follow a build in its coding chat.
- Read [Self-Improvement and the Learning Book](self-improvement) to see what your
  assistant learns from this work.
- Connect GitHub with [Plugins](plugins) to get pull requests instead of local
  branches.
- Review [Safety and Approvals](safety-and-approvals) before you let a project go
  all the way to main.
