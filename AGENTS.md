# Agent rules

Routing map for every coding agent in this repo. Detail lives in `docs/`; a folder
may add its own small `AGENTS.md` (60 lines max, enforced). `AGENTS.md` is the only
instruction file: a committed `CLAUDE.md` would hide it from Claude Code, and
`scripts/ci/check_agents_md.py` fails on one. A size gate caps this file at 150 lines
and 12,000 characters (`scripts/ci/check_agents_md_size.py`).

All code, comments, logs, docs and commits are in **English**. Exceptions: the locale
catalogs and speech-recognition vocabulary. Every supported locale is equal; runtime
output follows the one language resolver, never a hard-coded language.

## Local-only mode during a GitHub outage

If `git config --bool dodaios.localOnly` returns `true`, work and land **locally**
until GitHub is restored. Otherwise use the normal landing flow below.
- Never call `gh`, never run `git fetch origin`, and never run `git push`.
- Worktree from local `main` (`git worktree add -b <agent>/<topic> <path> main`); land
  with `python scripts/agent_land.py` (rebase, gates, tests, fast-forward local `main`).
- The done gate reports HOLD until GitHub verifies; resume with
  `git config --local --unset dodaios.localOnly` once GitHub is back.

## Commands

```bash
python scripts/ci/select_tests.py --changed-from <paths-file> --out sel.txt   # tests a diff can reach
python scripts/ci/run_tests_parallel.py --files-from sel.txt                  # run them in parallel
python scripts/ci/run_gates.py [--pr] [--only a,b]                            # static gates, same set as CI
python scripts/agent_land.py                                                  # push a draft and start CI only
python scripts/agent_land.py --approve                                        # mark ready and request merge queue
python scripts/dev_preview.py <PR number>                                     # register the PR and show its link only
python scripts/agent_done_gate.py                                             # verdict: DONE or what is left
cd dodaios/ui/web/frontend && npm ci && npm run build                         # frontend bundle into dist
```

`ruff check` and `mypy` use the settings in `pyproject.toml`. Fakes live in
`tests/fakes/`; do not mock what a fake already covers.

## Traps

- **The shared checkout stays on `main`.** Other sessions and the desktop app use it.
  Never edit, checkout, stash or commit there. Start every task in your own worktree:
  `git worktree add -b <agent>/<topic> <path> origin/main`. Hooks refuse direct commits
  on `main`. Never merge a preview there. After GitHub merges, fast-forward only.
- **Never `pip install -e` from a worktree.** That pin is the person's desktop app and
  its next restart would boot your branch with an empty `data/`.
- **The person's own Dodaios app always runs `main`.** Never run a branch in it. Try a
  browser checks by default. Launch a Dev window only at the user’s explicit request
  (docs/dev-preview.md, docs/dev-instance.md).
- **A pull request from outside the repository is read, never run.** Its code would run with the
  person's accounts. `dev_preview.py` refuses one; never pass `--run-untrusted-code`, and never
  commit, push or start a coding agent in a checkout of it (docs/dev-preview.md).
- **A probe against the running app spends real money.** Turns sent to it bill the
  person's own keys. Send one turn on a subscription or against `tests/fakes/`, never
  a loop against a paid provider.
- **Config is written only through `dodaios/core/config_writer.py`** (lock, temp file,
  BOM-safe). A raw write can leave the backend unbootable.
- **Every `subprocess` passes `NO_WINDOW_CREATIONFLAGS`** from `dodaios.core.process_utils`
  and reads stdout as UTF-8 (Windows defaults to cp1252).
- **No new work on the boot critical path.** Nothing initializes there; heavy engines
  load lazily. Never share a native inference engine between callers.
- **The serving process stays responsive (ADR-0049, the default architecture).**
  Work scales with change, never with agent count: read by offset or behind a size/mtime
  gate, push over `/ws` instead of polling, batch per-row requests, start-up work goes
  through `core/boot_queue.py`, nothing blocks the loop. Keep `tests/unit/perf/` and
  `scripts/bench/responsiveness.py` green; checklist in docs/performance.md.
- **Lean changes, no slop.** Smallest diff that fixes the cause; reuse before adding; no
  speculative layers, dead code or comments restating code. Measure before "faster".
- **A feature that goes, goes whole.** Removing or hiding something a person could use also
  removes, in the same change, its backend, routes, start-up work, settings, dependencies, CI,
  strings, tests and docs. Name in the PR what stays and why; what has to wait gets an issue.
- **Never swallow an exception** without logging, re-raising or saying why silence is
  right. Never add a config field nothing reads. Both are gated.
- **Secrets only through `get_secret`.** Never in code, config or a commit; voice and
  chat never accept one. Signing keys live only in GitHub Actions secrets.
- **Works for every user, not the maintainer's setup.** Every feature ships on Windows,
  macOS and Linux, including a headless server with no screen or audio; the base
  install boots without optional extras (docs/os-parity.md). A failure the person
  can hit is fixable inside the app, never "drop to a shell".
- **Agentic IDE features ship for every coding-agent runner, never one CLI alone.** Any thread UI,
  composer, tool-tracking, sub-agent display, or session-discovery change must wire the shared
  protocol/capability contract across all runners in `dodaios/agent_chat/runner_cli/plans.py` and
  ACP runtimes in `dodaios/agent_runtimes/acp.py`. Never hardcode a single CLI in routes or
  frontend views; gate on runner capabilities and document genuine CLI limits.
- **No product or competitor brand names** of other coding agents in prose, code or docs.
- **Docs change in the same PR as the feature** (gate `docs-follow-code`, docs/ci-pipeline.md):
  add what is new, delete what is gone. Still true? Commit line `Docs-Unaffected: <reason>`.
- **`README.md` changes only when the maintainer asks for it, and every update
  must update all `docs/i18n/README.*.md` translations too** (gated; docs/positioning.md).
- **Never "clean up" `openclaw` strings.** The external binary name and read-time
  aliases are load-bearing.

## Frontend

Name your agent and section via `agent_land.py --agent "task" --view chats`.
Never spawn the Dev app without an explicit request. Check the browser build,
layout, interactions and error states. For UI work attach 2–5 distinct local
PNGs showing steps and results. Check for private data and embed the pictures
in your reply. Never post screenshots or local paths on GitHub.
Use `--tested "English steps and result" --browser-proof` and repeated `--screenshot PNG "caption"`
to record evidence and release your slot. See docs/dev-preview.md. Never use
the person's app or acceptance controls. Report concrete blockers.

## Landing
`python scripts/agent_land.py` updates from origin/main, checks the worktree and pushes a draft.
CI starts before approval. Diagnose and fix failures. Push corrections to the same PR and repeat
the walkthrough for each new head. Use `--resume` after verification. Send the **personal test
link** printed by the done gate, agent name, PR, short commit and test steps in your reply. Check
local feedback with `python scripts/dev_preview.py <PR> --status`. A clear user instruction in
chat to merge this PR counts as approval. Use `--approve` without requiring a personal test click.
Feature reviews is optional. A fix request alone is not consent. After approval, fix failures on
the same PR with `--repair "reason"` and `--resume`. Recheck every head. Never weaken tests. If
behavior, scope, contracts, permissions or data handling change materially, use `--new-review` and
get fresh consent. See docs/ci-pipeline.md. No skip flags.

Check open PRs (`gh pr list --state open`) before you touch shared infrastructure.
A PR that fixes an issue says `Fixes #<n>`, one that touches it `Refs #<n>` (gate-checked).

## Ending a turn

You are done when `python scripts/agent_done_gate.py` says DONE; a Stop hook enforces
it (docs/agent-done-gate.md).

A standing instruction from the user, the person you are working for. It is about how
your turns end. A message with no tool call in it ends your turn, and the work stops
there until you are asked to continue. The user has seen you end turns in four ways
while work they asked for was still owed, and does not want any of them. One: a long
summary of what was done that closes by announcing the next step and has no tool call,
so the next thing never starts. Two: an offer to carry on with something unless the
user would prefer otherwise, which stops to wait for an answer the user was not going
to give. Three: a list of decisions for the user when, by your own account, none of
them blocks the rest of the work. Four: deciding that this is a good place to report,
because the turn has been long or a milestone is done. Status notes are welcome, and so
are your recommendations on open decisions, but put them in the same message as your
next tool call and carry on with whatever does not depend on the user's answer. If you
notice yourself inviting the user to redirect you or offering to wait, delete it and do
the next thing. The stops the user does want are the ones where nothing can move
without them, or where the thing blocking you is deliberately protected from you. This
does not override the need for confirmation on risky or destructive actions.

## Where the detail is

| Topic | Doc |
|---|---|
| CI tiers, merge queue, landing, releases, frontend bundle | docs/ci-pipeline.md |
| Done gate, hooks, issues | docs/agent-done-gate.md |
| Dev preview and the Dev app | docs/dev-preview.md, docs/dev-instance.md |
| Platform parity (Windows, macOS, Linux); risky-action policy | docs/os-parity.md; docs/risky-actions.md |
| Every page by subject; architecture decisions; learning loops | docs/README.md; docs/adr/, docs/decision-records.md; docs/learning-book.md |
| Marketplace plugin auth; owner's idea backlog | docs/marketplace/browser-auth-standard.md; docs/backlog/AGENTS.md |
