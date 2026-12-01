# Folio

Folio is where Dodaios looks after the person's coding projects on its own. It
reads the projects the person actively works on, proposes work, starts a
coding agent in the project, looks after that agent until the work is done,
checks the result and ends with a pull request or a merge. The person decides
per project how far it goes.

Code: `dodaios/folio/`. Routes: `dodaios/ui/web/folio_routes.py`
(`/api/folio`). The page is the sidebar section `folio`.

```
 read the project ──> propose ──> (seal) ──> worktree ──> coding agent ──> judge ──> critic ──> review ──> merged / closed
 (git, GitHub)        (scouts,    mode 1     (branch)     (looked after)   (checks)  (1 call)   (PR or     (learned)
                       1 call)                                                                  local)
```

## Nothing runs before the first visit

Until the person opened the Folio page once and confirmed which projects it
looks after, Folio makes no git call, no GitHub read and no model call. Opening
the page reads the IDE's project library and shows every project with a switch.

## Which projects

By default Folio looks after a project only when the person uses it
(`activity.py`). The reading is counting over the last 14 days: the person's
own commits, the coding threads that ran there (also in a worktree of the
repository; threads Folio started itself do not count), and whether they
opened it in the last week. A project counts as active when its score reaches 6 and a
quarter of the busiest project's score, so a library of twenty connected
folders and one real project yields one. Worktrees count for the repository
they belong to.

The person's switch per project always wins: `auto` (Dodaios decides), `on` or
`off`. A folder that is not a git repository is listed with the reason and
cannot run.

## The three modes

Set per project. Every project starts in mode 1.

| Mode | What starts a run | Where a run ends |
| --- | --- | --- |
| 1 | the person seals a proposal | a pull request held as a draft, or a local branch, for review |
| 2 | Folio, by itself | the same: nothing is merged unseen |
| 3 | Folio, by itself | merged on the default branch once the checks pass |

In modes 2 and 3 a proposal still waits for the person's seal when it is above
the project's level (below), estimated as large, typed in by the person (so
they see the objection first), taken from team talk, or when the project has no test command yet and
the proposal is not the one that sets one up. Folio starts at most four runs a
day per project by itself, and one run at a time.

### Nothing merges unseen (modes 1 and 2)

A draft pull request cannot be merged by anyone or anything on GitHub,
including a repository's auto-merge rule and its merge queue. So Folio opens
its pull request as a draft, and on every pass converts it back to a draft
and switches auto-merge off if something changed that. This also holds for a
pull request the coding agent opened by itself because the repository's own
instructions told it to land its work: Folio finds it by its branch, also while
the agent is still working, adopts it and holds it. The person's approval on
the page releases it: marked ready, merged when its checks pass.

### Mode 3 never bypasses a rule

A merge is asked for only when the checks on the pull request passed (or the
repository has none and fifteen minutes showed that). When a branch protection
rule refuses it (a required review, for example), the refusal is written on
the page and the pull request waits. Folio never uses an administrator bypass.

### Projects that are not on GitHub

A project without a GitHub remote, or one the person's account cannot push to,
gets the same review without a host: the change stays on a local branch
`dodaios/<topic>-<id>` in its own worktree, the page shows the file list and
the unified diff (`GET /api/folio/runs/{id}/diff`), and an approval merges the
branch into the default branch with a merge commit. The checkout that holds
the default branch must have no uncommitted changes; otherwise the merge is
refused with that reason and nothing is touched.

## Where proposals come from

- **Scouts** (`scouts.py`), plain Python: open issues that pass the code
  loop's triage (the person wrote them or labelled them for agents, clear
  scope, nobody works on them); source files the person changed in the last 30
  days that no test names; the file with the most open `TODO` / `FIXME` notes;
  and for a project without a test command, the proposal to set one up.
- **Ideas** (`explore.py`): once a day per project one model call reads the
  project's brief, what the person asked coding agents there lately, what
  earlier runs taught and what is already proposed, and proposes up to three
  pieces of work the scouts cannot see. A trial carries a hypothesis and what
  is measured; every idea carries the strongest objection against itself.
- **Team talk** (`signals.py`): when the Slack plugin is connected, the idea
  step also reads the newest messages that name the project (one search call a
  day per project, with the person's own permissions). They are other people's
  words: an idea the model says came from them has the source `signal` and
  always waits for the person's seal, in every mode. The messages are not
  stored.
- **The person**: an idea typed into the page. The same model call writes the
  objection before the person seals it.

A finding is proposed once (`dedupe`); at most eight proposals wait per
project. Text from outside (an issue's body) is data: it reaches the coding
agent in a fenced block, and a stranger's issue alone never starts anything.
A prompt states the goal and how success is recognised, not the steps.

## Looking after the coding agent

A run is an ordinary coding thread in the Agentic IDE, in a worktree of its
own, so the person can read every step. Nobody is there to answer it, so the
supervisor (`supervisor.py`) does:

- a question card is answered: decide yourself, take the option you
  recommend, carry on;
- a plan card is accepted: build all of it;
- a turn that ended is assessed. Open steps on the agent's own to-do list
  settle it without a model; otherwise one small model call reads the closing
  message. "Shall I continue?", a list of next steps or a part that is left
  mean it is not finished, and the agent gets a follow-up order that names
  what is open;
- work that looks finished goes to the judge and once to the critic; what
  they object to is the next order.

Limits fixed in code: at most 8 follow-up orders and 12 answered questions per
run, 60 minutes per turn, and an end when two orders in a row changed nothing
in the worktree. A usage limit ends the run as held: the proposal is offered
again after half an hour. How the agent works (its tools, its own sub-agents)
is its harness' business.

## Judge and critic

The judge (`checks.py`) is Python and the agent cannot talk past it: nothing
protected was touched (CI config, deployment, secrets, instruction files); the
stored checks of the area pass; the repository's own test command, read before
the run, passes; the commands the agent names as `CHECK:` lines pass when run
again. Where CI runs the test suite on the pull request and one of those
scoped checks covered the change, the full suite is not run on the person's
computer as well: CI runs it, and mode 3 merges only when CI is green. A suite
that does not finish in twenty minutes is remembered as too slow for a local
run and left to CI from then on.

The critic (`critic.py`) is one model call that sees the goal and the diff,
not the agent's account of it, and looks for real defects: a goal not met, a
test that cannot fail, wrong logic, an experiment whose numbers do not support
its conclusion. An objection goes back to the agent once. Without a model free
for it the change is marked "not reviewed", on the page and in the pull
request.

A failing check on the pull request goes back to the agent too, at most twice.

## What Folio keeps (`folio.db`)

One SQLite file in the data directory; no embeddings, no vector index.

| Table | Holds |
| --- | --- |
| `projects` | the person's choice, the mode, the activity reading |
| `proposals` | the proposed work with its prompt, hypothesis, measure and objection |
| `runs` | branch, thread, checks, critic verdict, pull request |
| `journal` | one dated line per step of a run |
| `checks` | reusable checks |
| `lessons` | what failed, closed, rejected and corrected runs taught |

**Reusable checks.** A `CHECK:` command that passed is stored as a candidate
with the folder its change lived in. When that change is merged, the check
becomes active: every later change in that folder is judged with it first. A
stored command runs without a shell, only when it starts with a known test or
lint runner and holds no shell syntax. A check that keeps failing is archived.

**Lessons** are found by words (SQLite FTS5 where the build has it) and put in
front of the next agent that works on something similar in that project.

## The level

A project's level, 1 to 4, is counted from its record (`capability.py`), not
claimed: 1 an isolated fix, test or clean-up; 2 a small feature; 3 a prototype
or a change across modules; 4 an architecture change. A project rises past a
level once 3 of its last 5 settled runs at that level were merged as built and
at most 1 of them failed or was closed. A run the person changed before
merging is not "as built". The page shows the counts, never a bare percentage.

## Who may do what

The choice of projects, the mode, a seal, an approval and switching the loop
back on need the person at the app's window. An agent with the control key can
read the page, add an idea, ask for changes and pause the loop; it cannot
approve its own work.

## Not built yet

- Work across several repositories in one run (level 4 work is proposed, and
  always waits for the person).
- A second critic on another model than the one that wrote the change.

## Tests

`tests/unit/folio/`: a scripted coding agent and a fake GitHub on real git
repositories. No model is asked and nothing reaches the network.
