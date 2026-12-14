# Agent done gate

A coding agent hands work back for local testing only when the exact PR head
has passed its applicable checks and is present on the person's local `main`.
Stop hooks run `scripts/agent_done_gate.py`. WAIT and FIX send the agent back
to work. Only DONE confirms completion of the current phase.

## Two phases of a pull request

1. **Awaiting local testing and approval.** Run `python scripts/agent_land.py`
   from the branch worktree. It runs the local checks, pushes a draft labelled
   `awaiting-approval`, waits for GitHub, and integrates the verified revision
   locally. The gate checks D1, D2, D4 and D5 again and checks for undecided
   issue mentions. DONE here keeps the branch tracked for follow-up prompts.
   Leave the PR open and let the user test on local `main`.
2. **Approved for merge.** Only after the user has tested and explicitly
   approved that revision, run `python scripts/agent_land.py --approve`.
   Approval checks the recorded preview, the current checkout and GitHub
   again. It records `Local preview / PR #<number>` for that head and requests
   the normal queue for that exact commit. A label alone cannot authorize
   the train. A changed head needs a new preview, user test and approval.
   Track the PR through the queue, merge, CI on `main` and local resync.
   If the approved head is waiting for train admission, wait for the queue
   without repeating `--approve`.

## Done

| # | Condition |
|---|-----------|
| D1 | Git confirms no uncommitted changes to tracked files outside `ignore_dirty`. The gate reports untracked files separately. |
| D2 | Local HEAD matches the open PR head exactly. After merge the PR head includes the local commits. |
| D3 | After approval, the PR has merged into `main`. |
| D4 | On an open PR, GitHub confirms the current revision is green, including `CI gate`, `CodeQL` and every applicable check. After merge the configured `main_workflows` succeeded on the merge commit or a later `main` commit containing it. |
| D5 | The actual local `main` checkout contains the verified PR head and current upstream main for testing, or the landed commit after merge. If a lock, dirty files or a conflict prevents verification, resolve the blocker without disturbing other previews. |
| D6 | Every issue the merged PR fixes is closed. |

The gate checks live evidence even when the previous landing command succeeded.
A successful workflow with skipped draft jobs cannot satisfy D4. Selected
lanes must run, while jobs outside the PR tier and unaffected paths may skip.
A successful analysis job alone cannot establish that the separate CodeQL
result passed. See [CI and local testing](ci-pipeline.md#locally-scriptsagent_landpy).

## Verdicts

| Verdict | Meaning | Stop? |
|---------|---------|-------|
| DONE | D1, D2, D4 and D5 before user testing, or D1 through D6 after merge. | yes |
| NONE | No branch work in this session. | yes |
| HOLD | Plain draft, opt-out label (`wip`, `needs-human`, `do-not-merge`, `no-auto-merge`), explicit `--hold`, or verified local-only landing. | yes, report outstanding work |
| WAIT | Pending or missing evidence, GitHub unavailable, train admission, merge queue, merge freeze or pending main CI. | no |
| FIX | Dirty branch, unpublished changes, failed or cancelled checks, stale or absent preview, conflicts or unresolved issues. | no |
| STUCK | Wait budget exhausted, repeated identical FIX or gate failure. | yes, report the blocker |

In a hook or named session, the default budget is three hours of WAIT or
eight identical FIX responses for the same branch, PR and revision. Diagnose
failures from the check details. Repair actionable problems and run landing
again for the new commit. Use `python scripts/agent_land.py --resume` to
continue verification of an already checked head without another push or
local test run. Never repeatedly rerun the same failing revision.

Only an explicit `git config --bool dodaios.localOnly` value of `true` selects
offline mode. It verifies the local branch and landing without contacting
GitHub. The resulting HOLD keeps the branch tracked until online verification.
An unavailable API never turns an online run into local-only success.

The hooks start the gate with the first `python` or `python3` on `PATH`.
Where that is older than the repository supports (macOS ships 3.9 as
`/usr/bin/python3`), the gate hands the run to a supported one: the
checkout's `.venv`, for a worktree the `.venv` of the checkout it belongs to,
then `python3.14` down to `python3.11` on `PATH`. Until 2026-11-12 it crashed
at import there and the hook swallowed the crash, so on such a machine no
agent was checked at all.

## Issues

A pull request that fixes an issue says `Fixes #<n>` in its body, so the merge
closes the issue. One that only touches it says `Refs #<n>`. While an open PR
names an open issue of this repository without either, the gate answers FIX:
the agent decides which it is. After the merge, an issue the PR fixes that is
still open is a FIX too, with the `gh issue close` command to run.

## Which branches

The branch checked out in the hook's `cwd`, plus every branch the session
created or pushed (`git worktree add -b`, `checkout -b`, `switch -c`, `push`),
read from the commands in the session transcript. Remembered per session in
`<git common dir>/agent-done-gate/sessions/`.

## Wiring

| CLI | Where | How it blocks |
|-----|-------|---------------|
| Claude Code (also other models run through it) | `.claude/settings.json` Stop hook | `{"decision": "block", "reason": ...}` |
| Codex | `~/.codex/hooks.json` via `scripts/install_agent_done_gate.py` | same JSON shape; trust the hook once (`/hooks`) |
| Kimi CLI | `~/.kimi-code/config.toml` via the installer | exit code 2, reason on stderr |
| OpenCode | `.opencode/plugins/agent-done-gate.js` | on `session.idle`, sends the next step as a prompt |

Codex and Kimi run `~/.agent-done-gate/hook.py`. That hook fires in every
folder a session runs in, so it runs the gate of a registered checkout only:
`python scripts/install_agent_done_gate.py` (once per machine and checkout;
`--check`, `--uninstall`) writes the primary checkout it is run from into
`~/.agent-done-gate/repos.json`. For a session in that checkout or one of its
linked worktrees the launcher runs the primary checkout's
`scripts/agent_done_gate.py`, never the session folder's own copy; every other
repository is left alone, whatever files it has. Run the installer again after
an update of the launcher: it replaces the copy in the home folder and adds the
registration a setup from before 2026-11-23 lacks. The launcher logs to
`~/.agent-done-gate/hook.log`.

While WAIT, the hook itself polls (up to `hook_wait_seconds`) before it answers, so
an agent does not spin. Agents can also wait explicitly:
`python scripts/agent_done_gate.py --wait`.

## Commands

```
python scripts/agent_done_gate.py            # 0 DONE/NONE/HOLD, 3 WAIT/FIX, 4 STUCK
python scripts/agent_done_gate.py --json
python scripts/agent_done_gate.py --wait     # poll while WAIT (up to 9 min)
python scripts/agent_done_gate.py --hold "the user wants this local"
python scripts/agent_done_gate.py --release
```

Use `--hold` only when the user asked to keep a branch local. For `--json`,
read `verdict` before reporting success. `may_stop` also covers HOLD, NONE
and STUCK.

## Merge freeze

A pull request labelled `merge-freeze` holds `main` still for up to two hours
(`scripts/ci/merge_freeze.py`): the gate answers WAIT for other PRs,
`scripts/agent_land.py` defers queue entry, and the merge train enqueues
nothing. An older label no longer counts.

## Configuration

`.github/agent-done-gate.json`: `required_checks`, `main_workflows`,
`ignore_dirty`, `wait_budget_hours`, `fix_budget_blocks`,
`hook_wait_seconds`, `poll_seconds`.
