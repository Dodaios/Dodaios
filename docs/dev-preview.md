# Try a pull request before it merges

The person's own Dodaios app always runs `main` from the main checkout.
A pull request or branch is tried in the **Dodaios Dev** app
([dev-instance.md](dev-instance.md)), never in the person's own app.

## Feature reviews

Start in a worktree based on current origin/main. The first landing starts a
loopback-only review service on port 48970. It survives the CLI invocation.
Use `python scripts/dev_preview.py --center` to start it again after a reboot.
Use one repository per machine on this port. Keep the checkout that launched
the service available while it runs.

```bash
python scripts/agent_land.py --agent "Settings layout" --view settings
python scripts/dev_preview.py 1423  # register only
python scripts/dev_preview.py 1423 --browser  # optional browser test backend
python scripts/dev_preview.py 1423 --capture settings
python scripts/dev_preview.py 1423 --tested "Opened Settings and verified the compact layout" --screenshot start.png "Open Settings" --screenshot result.png "Compact layout"
python scripts/agent_land.py --resume
python scripts/dev_preview.py 1423 --status
python scripts/dev_preview.py 1423 --stop
```

A number alone registers the revision and prints a test link. Push, resume,
status and CI never spawn a Dev app. Only an explicit user request permits
`python scripts/dev_preview.py 1423 --desktop`. The browser mode returns a
loopback URL without a desktop window. An existing browser test can submit
`--tested "steps" --browser-proof` with screenshots without creating any slot.
The personal reviewer explicitly chooses browser or desktop for each launch. On a headless Linux machine without a
display it serves the same build over loopback. On desktop systems the window
title starts with the PR number and agent label, followed by Agent 1–3 or Review.
The personal slot is separate from the three agent slots. Three agent processes can run in
parallel. A fourth waits in FIFO order. An agent slot expires after 30 minutes
of running time or is released by completing the test. Each launch uses a
new profile, data directory and loopback web port. Builds are serialized and
cached by revision in the local user cache. Agent names default to branch names.
The window caption identifies the PR, agent and head. Personal desktop tests open the normal chat, project sidebar and activity panel. Browser links and the review queue stay separate from the desktop launch. Keep labels and published
walkthrough notes free of private information. The notes go to the GitHub PR.

For the person, send the local review link ending in `#<number>-<full SHA>`.
The link identifies the revision. The local Code Review view opens the
center inside the desktop app when the service is available. The page has
two panes. The left one lists every review in three groups: Ready, In
progress and Finished. The right one shows the chosen review: its state,
the coding agent, the screenshots in a large viewer and the agent's notes.
A ready review has one **Merge** button. One click sends exactly the shown
commit to the merge queue. The service first checks that the head is
unchanged, the required checks are green and, for a UI change, that the
agent's evidence exists. A personal test is optional: the reviewer can first
open a browser or desktop test from the same toolbar.

The coding agent comes from the person's own running app, which keeps a
record of the pull requests each coding thread opened, for every runner.
**Open in Dodaios** shows that thread in the app's main window and brings
the window forward. The service only uses routes the app already serves on
loopback and opens only a thread the app named for that pull request. A
pull request from a terminal pane or another machine has no thread. The app
must run and have GitHub connected.

The page follows GitHub: on start, every two minutes and whenever it is
opened, a pull request merged or closed anywhere else moves to Finished. A
link with `#<number>-<full SHA>` opens that review.
Alternatively, the person can tell the agent to merge in chat.
That instruction does not require opening the review center or recording a
personal test. It carries across same-scope repairs as described in
[the pipeline guide](ci-pipeline.md). The reserved fourth slot remains theirs until they end the test.
Closing a PR requires confirmation and leaves its branch intact. Feedback
stays local. The agent checks it using --status. Choose two to five ready
items for a combined test against current main. Conflicts halt preparation.
No combined result can be accepted or pushed. A new head needs new evidence.

The service checks repository identity, membership, branch tip, CI and CodeQL.
It rejects forks and stale revisions. Builds run as the local OS user. They
are not a security sandbox. Never run untrusted code. The preview environment
filters credentials and redirects the home directory and configuration.
This workflow guards local acceptance, not independent administrator actions
on GitHub. All preview processes and URLs are local to the development machine.

## UI evidence

Use an isolated test profile and non-sensitive sample data. Show the starting view,
the changed action and its result. The optional capture command requires Playwright
with Chromium and only visits the running agent slot or the local review center.
It saves drafts locally for inspection. Check them before sharing. Manually captured
PNGs work without Playwright. Use 2–5 distinct PNG files up to 10 MiB each, with
short captions. The CLI prints the personal link. Include the reviewed images
inline in the chat reply as well. Only English test notes go in the GitHub PR.
The review gallery reads images from the local cache by PR, head and content hash.
A new push requires new evidence. Old images are not attached to new revisions.

## Legacy desktop mode

Use `python scripts/dev_preview.py --legacy-desktop --desktop main` only for explicit
desktop diagnostics, never for parallel PR reviews. It uses one shared Dev
checkout and the user's accounts. Only this mode supports branch names and
the legacy desktop stop command.

## Pull requests from outside the repository

Loading a pull request runs its code on this machine with the accounts of
whoever runs the command: its npm scripts, its build and its app. The Dev app
has its own data folder, but the code has the whole machine.

In legacy desktop mode the launcher loads a pull request only when

1. its head commit is the tip of a branch of `origin` (only someone with push
   access puts a commit there; the head of a fork's pull request is on none).
   `origin` is asked at that moment, and no answer counts as no; and
2. where `gh` answers: it comes from this repository and its author is an
   owner, member or collaborator.

Any other pull request is refused before anything of it is checked out. Read
it on GitHub instead (`gh pr diff <number>`).

`--run-untrusted-code` lifts the refusal. It is for a person who has read
every changed file. Such a load never shares the main checkout's
`node_modules` (it gets an install of its own), always builds, and leaves no
build behind for a later load to reuse.

The same holds for any other way of running such a pull request. Look at it
in a linked worktree (`git worktree add`), never by switching the main
checkout to it, and do not commit, push or start a coding agent in that
worktree: the commit and push hooks run that tree's `scripts/ci/` files, and
the coding CLIs run the hooks its `.claude/`, `.codex/` and `.opencode/`
folders name.

## Agent responsibilities

Inspect the change in your assigned preview and repair issues before handoff.
Never use the legacy untrusted flag. Existing worktrees must adopt the new
pipeline before using the pooled workflow. There is no automatic approval of
older pulls or publication of test evidence on behalf of another session.

## Smoke check of the legacy desktop app

After a preview is up, `python scripts/smoke_app.py` runs ten checks in the Dev
window over its debugging port: the window loads, the lead chat takes a
message, a thread opens, the Agentic IDE shows a pane, the dictation and voice
status endpoints answer, and the Nodes, Settings, Plugins and Agents views
open. Each check prints PASS, FAIL or SKIP (nothing to check, for example no
thread yet). A FAIL saves a screenshot under `logs/smoke_app/<time>/`. The
script only talks to the Dev app (`data-dev`); it exits 2 when none is
running. `--only <text>` runs the checks whose name contains the text.
