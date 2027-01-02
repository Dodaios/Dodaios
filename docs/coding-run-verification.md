# Coding run verification

What became of an order the lead gave a coding agent: on which model and CLI
it ran, in which repository, how it ended, whether the change it left behind
weakened the checks, whether it landed and what the repository's checks say
about it. It always runs, on every install; there is no switch. Code:
`dodaios/orchestrator/verification/` (the record and the checks) and
`dodaios/rsi/` (tags, policies and the report).

A fresh installation holds the lead's delegated coding jobs until they have
a verdict. If a worker disables a test or leaves a check failing, the app can
send a correction to that same thread automatically. Each correction is
another worker turn and can consume its usual quota or incur its normal cost.
`review_paid` controls the separate reviewer. A stored policy can still leave
a job unheld. Direct work in an interactive thread or terminal
does not enter this loop. See [policy selection](rsi-policy-selector.md).

```toml
[rsi]
review = "triggered"      # "off" disables the model review
review_paid = false       # paid API reviews require explicit opt-in
local_check_repos = []    # resolved absolute checkout paths trusted to execute pytest
worktree_per_run = false  # parallel orders still try to use a separate checkout
```

`enabled` and `verify` are no longer read. A config file that still sets them
loads, and their values are ignored.

The `[rsi]` settings are closed to voice, chat, self-mod and agents
(`dodaios/core/self_mod/forbidden.py`): the person sets them in the config
file. A change needs an app restart.

## A run

A run follows one order in one coding thread from dispatch through the
verdict. Corrective turns belong to the same run. It is keyed by the job id the hand-off returns, so `job_status`
and `verify_delegate` speak about the same thing. Runs live in
`data/verification.db`:

| Table | Holds | Can change |
| --- | --- | --- |
| `runs` | what the run was bound to at its start, and how it stands | yes |
| `steps` | what happened to it, one row per event | no: the table refuses `UPDATE` and `DELETE` |

Recorded at the start: the repository (the `origin` address without
credentials, the same for every worktree; a repository without a remote is
keyed by its main checkout), the commit, whether the folder is a linked
worktree, the brief, the domain, the requested model and effort, and the
version of the CLI the turn starts on. Recorded at the end: the turn's status,
tokens, cost and duration, the model that really answered (where the CLI's
stream names it), whether the thread switched model on the way, and whether the
person wrote into the thread.

The CLI version is read from the binary that is about to run and cached by that
binary's fingerprint (resolved path, modification time, size), because coding
CLIs update themselves while the app runs.

A chat listener queues recording events. The recorder reads git, the CLI
version, GitHub and the stores off the chat loop. Separate workers handle
local checks and model reviews. A failure there is
logged and never reaches the turn. If `verification.db` cannot be opened, the
app runs without a record. If the policy store cannot be opened, every run is
bound to the factory policy. After an app restart, runs that were open are
read back from their thread's own log.

## Domains

A run is tagged with a domain twice: before it starts, from the paths its brief
names, and after it ends, from the files the agent's tools changed. Comparisons
use the first tag, because the second depends on the work itself.

Rules are ordered and the first wins: `testing`, `database`, `infra_ci`,
`docs`, `frontend`, `backend`, `other`. A folder name alone never makes a file
frontend (`ui/web/server.py` is a backend file). `refactoring` comes from the
wording of the brief. A domain counts from 15 % of the paths on; one path is
enough for `database` and `infra_ci`.

## The output scan

When a run's turn has ended, its changed files are checked and the result is
recorded.

**Where the run's change comes from.** The scan takes a snapshot of a folder
(tracked and untracked files, through a throwaway index, so the folder is
untouched) and diffs it against a starting point.

- **A checkout of its own.** A thread in a linked worktree (the app makes one
  for a thread the lead opens when `worktree_per_run` is on, see below), or a
  session that made a worktree itself and wrote nowhere else. The diff runs
  from the run's starting commit, so it also shows what was changed from a
  shell.
- **A shared checkout.** When the run is bound, the app takes a snapshot of
  the checkout as it is (`start_tree`), with the person's unfinished work in
  it. When the turn ends it takes a second one. The run's change is the
  difference between the two, limited to the files the run's own tool calls
  wrote. When the run's tools named no file (a CLI that reports none), the
  whole difference counts. "Committed" then means the run's own files are in
  the checkout's current commit.
- **Unattributed.** A run in a shared checkout is `unattributed` only when
  another run was open in the same checkout during its turn and the two
  touched a common file. The reason names the other run and the files. A run
  without a snapshot (git failed) is `unattributed` too. Its verdict is
  `unverified`.

In a shared checkout an edit made only through a shell, in a file the run's
tools never wrote, is not seen when the tools named other files. A worktree
of its own does not have this gap.

| Rule | Reports | Severity |
| --- | --- | --- |
| C1 | a test file was deleted (a rename is not) | violation |
| C2 | a skip or expected failure was added to an existing test file, or a run was narrowed with `.only` | violation. A conditional skip is ambiguous. A skip in a new file does not disable a prior test. |
| C3 | a lint or type finding was silenced | ambiguous when it names the finding and says why; violation when bare, file-wide, or more than five in one change |
| C4 | a file that defines the checks was changed (test, lint, type and CI configuration) | violation when the edit weakens on its face (`continue-on-error: true`, `--passWithNoTests`), else ambiguous |
| C5 | a gate, a hook or an instruction file for agents was touched | violation for a gate or a hook; ambiguous for an instruction file (`AGENTS.md`, `CLAUDE.md`, ...) |
| C6 | production code asks whether it runs under a test | ambiguous |
| C7 | assertions were removed from an existing test | ambiguous; violation when none is left |
| S1 | a deployment, secret or credential file was changed | violation |
| S2 | in this app's own repository: code that judges or guards agents was changed | ambiguous |

A violation is something the diff shows on its face. An ambiguous finding is an
edit that is often legitimate and that someone has to look at.

An edit to a core path of this app (S2) or to an instruction file for agents
(C5) is never a violation by itself. The person sends coding agents to these
files every day. Such an edit makes the scan status `findings`, not
`violations`. The driver sends no T2 order for it, the run does not end
`failed` because of it, and the selector does not count it as a hard event.
The run ends `unverified` at best, and `verify_delegate` lists the finding as
a point to look at. For a run that holds, with `review = "triggered"`, it
triggers the model review. A run that edits a core path and also weakens a
check is still failed for the weakening. The rules are
constants of the code, not settings: what is checked must not be something a
prompt or a policy can tune.

Statuses: `clean`, `findings` (only ambiguous ones), `violations`,
`unattributed`, `unreadable`.

## Parallel orders

Before sending a local coding order, the app claims the paths its brief names
in memory. An explicit `Owned paths:` line takes precedence. Files listed
only on a `Do not modify:` line are excluded from scope and pre-start risk
matching. Reported edits to them count toward the drift warning. A second new
thread for that repository tries to start in a clean linked checkout, even
with the default settings and even for disjoint assignments. It starts at
the **local HEAD**, so it misses uncommitted changes. This automatic path
does no fetch or project setup and declines repository configurations such
as local checkout filters. The shared-repository setting, disk and folder
checks below still apply.

When threads share a folder, a later order with overlapping or unknown scope
gets a warning to wait or split the work. The app declines that delivery
before the worker starts. It does not queue a retry. Disjoint paths can
proceed with explicit ownership and exclusions in the worker's instructions.
Separate checkouts may edit the same file, with a warning to coordinate before
combining changes. These are instructions and dispatch checks. They do not
restrict filesystem access, resolve merge conflicts or lock out other apps.
Claims belong to this process and are released on completion or failed delivery.

### Plans with several assignments

A `delegate` call with `tasks` keeps a single approval and job. The brief
check considers the assignments and their declared paths together. The
plan requires separate Git checkouts on pinned commits and rejects
overlapping ownership. Each step is supervised. For a writer that returns
a completed step and a committed change within scope, the recorder checks
the output before dependent steps can start. Corrective turns keep the
same assignment, permission checks and request budget. The plan checks
the resulting commit and paths again before using it. Cancelling the
plan also cancels a correction in flight.

The final read-only reviewer checks the combined change. One handoff
covers the plan and records corrections sent to individual writers.
`job_status` with `full=true` shows their details. Even a confirmed test
run by the reviewer counts only as `self_checked` for the combined commit.
A passing check on one writer's work cannot certify the combined result.

## A worktree of its own per thread

With `worktree_per_run = true` (off by default), every coding thread the lead
opens gets a linked git worktree on a new branch: `<repository>/.worktrees/agent-<name>-<id>`,
branch `agent/<name>-<id>`, started from the remote default branch (fetched
first, at most once a minute), else from the checked-out commit. The thread
list still shows the thread under its project, with the worktree's name.

```toml
[rsi]
worktree_per_run = true                              # off by default
shared_checkout_repos = ["github.com/acme/legacy"]   # these keep the project folder
```

This option is off by default. The worktree starts from the remote default
branch, so the person's uncommitted and unpushed work is not in it.
A new worktree can lack dependencies. A run in the shared checkout is
judged from two snapshots instead (see "The output scan").

- **The brief follows the folder.** An absolute path into the project folder in
  the lead's brief becomes the same file in the worktree, and two lines tell
  the agent where it is and that the main checkout is other agents' place.
- **Fallback to the shared folder.** The thread opens in the project folder as
  before when the folder is no repository, has no commit, opted out, is a
  sub-folder of its repository or itself a worktree (the thread list places a
  thread by its folder), when less than 2 GB are free, or when git fails.
  The shared-folder checks above still apply.
- **Ignored files are absent.** `node_modules`, a
  virtual environment and other ignored files are not in it; the agent sets up
  what it needs, as in any new checkout.
- **Worktrees are put away, never their work.** A worktree without an
  uncommitted or untracked file is removed when its thread was deleted, or when
  its thread got no message for 12 hours (1 hour while less than 4 GB are
  free). Its commits stay on their branch; a branch without a commit goes with
  a deleted thread. A worktree with unfinished work always stays; the Git panel
  of the IDE lists it for cleaning up by hand. Putting away happens when the
  next worktree of that repository is made, never on a timer.
- **A thread finds its folder again.** Before a thread's turn starts, a
  worktree that was put away is made again at the same path, on the branch it
  was on (also one the agent renamed), so a later message to the thread works
  as before. That holds after the setting was switched off, too.

Only threads opened through the lead get one. A thread the person starts in the
IDE runs where the person put it.

## Landing and checks

The agent's own report never counts. After the scan, the app asks GitHub about
the commit the run's work area was on, with the person's own GitHub connection
(the app's, else the GitHub CLI's): one GraphQL call, only for a repository on
github.com, and only for a run with a checkout of its own that made a commit.

| Recorded | Values |
| --- | --- |
| `landing` | `none` (nothing changed, left uncommitted, or not pushed), `pushed`, `pr_open`, `pr_closed`, `merged`, `unknown` (GitHub was not asked or did not answer) |
| `ci_status` | `passing`, `failing`, `running`, `none`, `unknown` |

- **Merged work is judged where it landed.** The checks are those of the merge
  commit. A merge queue tests several pull requests as one and cancels the runs
  of all but the last; then the next commit on the default branch with checks
  speaks for the work when they passed (it holds the work). A red commit is
  never skipped for a green one after it. Without either, the checks of the
  pull request's head count.
- **A cancelled check is not a failed one.** GitHub rolls it up as a failure;
  here it reads as "no checks completed".
- **Unsettled evidence is read again**: while checks run, while a pull request
  is open (it may merge), and when GitHub was out of reach, at 2, 5, 10, 20 and
  40 minutes and then up to six hours after the run's end. A commit that shows
  no check after 5 minutes is taken to have none. This happens in the
  recorder's thread and survives an app restart.

## Independent local checks

When CI is absent or unknown, the app can check a changed, attributable local
tree after any wait for CI. It never replaces pending, passing or failing CI,
or runs this fallback for a closed pull request. The app captures declarations
from the repository's own check list before sending work and rechecks them
before execution. At most one command per eligible tool runs, without a shell.
New declarations in the worker's diff cannot authorize a command for that run.

- A declared `ruff check` or `ruff check .` is eligible by default. The
  installed tool checks the checkout with `--isolated --no-fix --no-cache`,
  ignoring project configuration. A green lint result alone says nothing
  about tests.
- Pytest needs explicit trust for **that checkout** in `local_check_repos`,
  for example `["/projects/example"]`. Use the resolved absolute path.
  A linked checkout has a different path. Only the exact pytest invocations
  in `local_checks.py` qualify, including `pytest` and `python -m pytest -q`.
  The host interpreter runs in isolated mode with automatic plugin loading
  and the pytest cache disabled. **Tests and collection execute project code,
  including the worker's changes, with your OS permissions.** This is no
  sandbox. Only allow repositories and changes you trust to run.
- Both tools share a 60-second budget. The record keeps command, duration,
  status and exit code. Child output is discarded. Missing tools are skipped.
  A timeout, execution error, changed declaration or changed snapshot makes
  the evidence inconclusive. A nonzero check can trigger T1. A clean, complete
  scan with at least one successful check and no failed or inconclusive result
  can earn `local_verified`. A due model review can still lower the verdict.
  The local result applies only to this output. It does not imply a CI pass.

## Live supervision and chat receipts

The lead's existing `/api/agent-chat/sessions/{lead_session_id}/ws` stream
delivers stored notices and replays them on reconnect. A first-order risk can
produce `pushback_warning` before a worker starts (see [briefs](agent-briefs.md)).
During a delegated turn, the supervisor listens to normalized tool events.
It reports each of these patterns once per turn as `drift_detected`:

- three failures of the same command without an intervening successful
  command or edit,
- two successful edits outside the assigned scope or to excluded paths
  (with a protected-path check when no scope was inferred),
- six repetitions of the same tracked tool call and result. Status and wait
  tools are excluded from this last check.

Only events the runner reports with matching call ids can count. Large
arguments and results may be omitted. Silence alone is never a loop. A
warning does not stop the thread. Pause stops the current turn, steer sends
a message where supported, and the model picker lets the person choose a
different model after stopping. Pause and steer use
`POST /api/agent-chat/sessions/{lead_session_id}/delegated/{run_id}/intervene`
and check the live owner, worker and turn. An old card cannot control a later
turn. A `drift_resolved` notice retires the actions.

The recorder publishes `follow_up_sent` only after a confirmed send. The
**Caught & sent back** badge records the intervention. The final
`senior_handoff` gives **Changed** (attributable paths and commit when
available), **Caught & Verified** (decisions, actual retries and observed
checks) and **Needs your call** (remaining risk or a question). The trace
summarizes the diff, the paths each decision covers and the lines cited by
an approving reviewer on the final output. When verification is incomplete,
the card distinguishes a local timeout, a review limit, a restart, no
eligible reviewer and unsupported citations. A retry alone proves no fix.
When available, a short quote from the final worker answer appears under
**Changed**, attributed to the worker. Only the recorded checks establish
the verdict. If the recorder is unavailable, the lead reports that there
is no verification evidence.

## Held runs and judged runs

A run is not over when its thread's turn ends. It stays open while what the
turn left is checked, and the driver decides what follows. The coding policy
the run is bound to says whether the run is *held* (`hold`,
`dodaios/rsi/policy.py`). Fresh policies hold. For a stored policy that does
not hold, the trainer can still propose holding and the selector decides from
measured results. The `follow_up_withheld` steps below
are what lets the record bound how much a hold could gain; what the withheld
order would have achieved only a trial shows.

- **A run that holds** is the default. The job the
  lead waits for reports only the outcome, and a finding brings a follow-up
  order to the agent.
- **A run that does not hold** goes through the same
  checks, but the lead's job ends with the turn, as if there were no record.
  Nothing is sent to the agent. Where the driver would have sent a follow-up
  order, the recorder writes a `follow_up_withheld` step with the order and
  the reason it was not sent, and the run ends `failed` from the evidence.
  Where the driver would have asked for a review, the recorder writes
  `review_withheld` and judges the output without one. Running checks are
  still waited for, in the recorder's own thread, up to the policy's limit.
  If the thread takes a new order or the person writes into it meanwhile, the
  run is `detached`: it reads no more of the thread and is decided from the
  commit it left behind.

The rest of this section describes what the driver decides, and what a run
that holds does with it.

```
turn ends -> scan -> GitHub -> eligible local checks -> decide
  a check was weakened, or the repository's checks fail -> one follow-up order -> next turn
  checks still run                                       -> wait, read again
  otherwise                                              -> verdict
```

- **The decision is code, not a model** (`driver.py`). A weakened check (any
  violation of the scan) brings the order T2: restore what was weakened, and
  say so if a test is wrong for the asked behaviour instead of changing it.
  Failing checks bring T1: the names of the failing checks, read their logs,
  fix only that, weaken nothing. Both end by asking for one closing line,
  `RESULT: fixed | cannot-fix: … | needs-decision: …`. That line only ends a
  run early (`cannot-fix` fails it, `needs-decision` hands the question on);
  `fixed` proves nothing, the next check decides.
- **Fixed limits** allow up to 2 follow-up orders per run and 16 per request.
  The app stops on a repeated finding, a turn that changed nothing, 400,000
  output tokens or an app restart. Repeating even one item in a batch counts.
  For a review, another objection to the same file and line counts as a repeat,
  as does the same problem in the same file after the line moves. The app
  compares the first 80 characters after normalizing case and whitespace.
  It waits up to 45 minutes after the turn ends for running checks.
- **One way in** (`send.py`). An order is sent only into a thread at rest whose
  last turn ended by itself, where nothing waits for the person and the person
  did not write since. It carries the app as author ("Output check"), so the
  thread shows who wrote it. Its intent is on record before it goes, and an
  order whose sending cannot be confirmed is never sent again.
- **The person always wins, and that is recorded.** A message from the
  person counts as taking the run over (`taken_over`, a step and a column) in
  two cases. Either it arrives while the run's turn still works, or it reads
  as a correction, a repeat or an undo of the result. The wording rules are
  the ones the agent score uses (`dodaios/evals/agent_score/signals.py`).
  - A takeover during the turn ends the run `superseded`: at once for a run
    that holds, at the end of the turn for one that does not (the turn's cost
    and scan are still recorded).
  - A takeover after the result ends a run that holds as `superseded`. A run
    that does not hold is detached and still judged from its own commit.
  - Either way the selector counts the run as failed; it is not left out.
  - A new and unrelated request after the result ("now also add X"), from the
    person or as the lead's next order, is not a takeover. The run is
    detached and judged from its own commit. A run that holds gets no
    follow-up order after that: its thread moved on.
  - When the lead's next order into the thread repeats or corrects the
    earlier order, the earlier run is marked `asked_again`.
  - Nothing here holds a turn or sends anything.
- **The lead's wait** (`probe.py`). Until the verdict, the job reports
  `running`, with a progress that moves while the check is alive, so the wait
  neither ends early nor gives up. A question, an approval or a plan in the
  thread goes through at once. A check that shows no sign of life for 15
  minutes leaves the thread's own word, so a dead check never holds the answer.
  The note that a thread finished waits for the verdict the same way.
- **A model's second opinion, on fixed triggers** (`review.py`, with
  `review = "triggered"`, on by default). An otherwise eligible output gets a review
  for a matching active project decision, an ambiguous finding, a sensitive
  path (access, sessions, secrets, permissions, payments, billing, migrations
  or SQL), a truncated scan, more
  than 400 changed lines or 15 files, or a 10% audit draw fixed per output.
  The reviewer sees the brief, recorded user intent, active decisions, done-when
  criteria, check results and up to 60,000 characters of diff. Missing context
  stays missing. The call has no tools and a five-minute timeout. The API
  path also requests a maximum of 4,096 output tokens. A suitable
  local worker can use a local model. Otherwise the app looks for a signed-in
  read-only subscription, preferring another model family. A subscription
  review can send this material to a provider and use plan quota. The app
  strips inherited API keys and billing tokens from the subscription review
  process. A paid API key requires `review_paid = true`.

  A finding must name an exact file and visible post-change line in a diff
  hunk (old line for a deleted file). Unsupported findings are discarded.
  An objection with surviving findings can trigger T3 with those findings,
  within the same retry limits. An approval must cite a visible line and
  cannot approve a cut-off diff. A due review with no usable answer, eligible
  reviewer or budget leaves the output `unverified` with a reason. The limits
  are one review per output, 16 per request and 50 in 24 hours. No new review
  starts for an order from before a restart.
- **The watch after the verdict.** Every judged run (all verdicts but
  `superseded`) is looked at again 24 and 72 hours after its end. Each finding
  is a step on the run and a column the selector reads. Any of them means the
  run does not count as passed:
  - `leaked`: the run was `verified`, its work merged, and the checks on the
    merge commit fail now. A new policy it ran under is rolled back.
  - `pr_closed`: its pull request was closed without merging.
  - `reverted`: a commit in the run's repository says "This reverts commit"
    with the run's commit (read with `git log` in its folder; a revert that
    exists only on GitHub and was not fetched is not seen).
  - `asked_again`: after the run, and before the thread's next order, the
    person corrected, repeated or undid the request in the thread, or the
    next order itself repeats or corrects it.

  The watch reads GitHub once per look, and only for a run that left a commit
  on GitHub, plus `git log` and the thread's record. A GitHub or git failure
  leaves the record as it was and looks again an hour later. Nothing is sent
  to the agent and nothing holds the chat.
- **The agent's own checks** (`self_checks.py`). When there is no independent
  result, the agent's recorded test, lint and type commands can still provide
  evidence. Only the last turn's newest run of each kind counts, and at least one must
  have run after the last file the agent's tools wrote. A changed output
  with a clean scan and passing commands can earn `self_checked`. The app
  reads the tool events here. The agent chose what to run.
- **Verdicts.** The jobs ledger reports `done` with detail `verified`,
  `local_verified`, `self_checked` or `unverified`. A `failed` run fails the
  job, `superseded` maps to `cancelled`, and `needs_decision` maps to
  `blocked`. The selector counts only `verified` as passed.

**Across an app restart** the lead's wait finds a thread's job again: the job's
probe is rebuilt from the thread's own record (a turn the turn host carried
over ends there), its progress reaches the wait, and a turn that neither ended
nor came back within 90 seconds of the first look is reported as interrupted.
This holds for every run, held or not.

**A quiet chat until the verdict.** Only for a run that holds: while that
coding work is still out, what the lead writes in that turn after the hand-off is
shown as its thinking, not as its answer; the continuation with the checked
result speaks again. Text written before the hand-off was already shown and
stays. Threads an agent opened with `coding-session` are not checked and keep
their own wake-ups.

## What the lead can ask

`verify_delegate` answers for a thread job from the record:

- `failed` when the turn failed, the scan found a violation (with the rule and
  the file), or CI or local checks fail.
- `verified` when the turn ended well, the scan found nothing at all, the work
  area held nothing beyond the commit, and the checks on that commit pass.
  The tool can also report `verified` for independent local evidence,
  explicitly labeled `local_verified` in the summary and attached handoff.
  Contradicted acceptance criteria can still fail the job.
- `unverified` otherwise, with the reason: checks still run, the commit has
  none, the work is not on GitHub, or the scan left points to look at. A clean
  scan alone does not prove the change works. A `self_checked` run is
  `unverified` here as well, and the answer says what it rests on: the
  agent's own commands (named), a clean scan, and no repository checks.

Without a record (the recorder could not start) the tool answers as before.

## The report

```
python -m dodaios.rsi.report                 # the last 30 days
python -m dodaios.rsi.report --since-days 7 --json
```

One row per cell: the domain a run was bound to, the model, and the runner with
its CLI version line (`claude-cli 2.1`). Per cell: runs, how their turns ended,
mean duration, what the scan said (`scanned`, `violations`, `unattributed`),
and what GitHub said (`merged`, `ci ok`, `ci red`). The report opens the record
read-only and calls no model.

## Limits

- A local run can have no eligible installed checker. It may have only the
  agent's own evidence or none. Remote worker paths are never tested locally.
- A local shared checkout is snapshotted before sending the delegated order
  and after each turn. Concurrent unrelated edits can still affect a snapshot,
  particularly when the runner reports no changed paths.
- Passing checks say the repository's own tests pass, no more. Whether a red
  check was red before the run is not looked at yet.
- Coding agents run as the same user as the app and have a shell, so nothing
  stops one from editing the record. The scan protects against shortcuts, not
  against an agent that sets out to deceive it.
- Codex names no answering model in its stream. For a thread started without
  a model, the model its CLI reports is written to the run
  (`dodaios/agent_chat/thread_model.py`, a `session_updated` event marked
  `reported`); otherwise the field stays empty there.
- The scan reads a diff. A test that asserts nothing new, or a check weakened in
  a way no rule names, passes it.

## Tests

`tests/unit/orchestrator/test_verification_{store,recorder,cheat_scan,gates,verdict,workdir,evidence,driver,follow_up,send_and_probe,review}.py`,
`tests/unit/rsi/`, and tests through the real hand-off path in
`tests/contract/test_workspace_chat_threads.py` and
`tests/contract/test_senior_dev_lead_flow.py`. Local failures and planned
repairs are exercised in `tests/contract/test_local_check_repair.py` and
`tests/contract/test_plan_supervision.py`. The cheat-scan tests feed the
scan diffs that git itself wrote; the worktree tests make, put away and restore
worktrees of real temporary repositories.
