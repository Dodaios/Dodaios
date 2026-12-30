# Ideas & Implementation

Ideas & Implementation (internally Folio) is where Dodaios looks after the person's coding projects on its own. It
reads the projects the person actively works on, proposes work, starts a
coding agent in the project, looks after that agent until the work is done,
checks the result and ends with a pull request or a merge. The person decides
per project how far it goes.

Code: `dodaios/folio/`. Routes: `dodaios/ui/web/folio_routes.py`
(`/api/folio`). The page is the section `folio`, opened from the quick switcher.

This guide says "seal" for the person's go-ahead on a proposal, as the code and
the route do (`POST /api/folio/proposals/{id}/seal`). On the page the button
reads "Build it", and the list of settled runs is the "History".

```
 read the project ──> propose ──> (seal) ──> worktree ──> coding agent ──> judge ──> critic ──> review ──> merged / closed
 (git, GitHub)        (scouts,    mode 1     (branch)     (looked after)   (checks)  (1 call)   (PR or     (learned)
                       1 call)                                 │                                local)
                                                               └──> declined: changed nothing and said why (learned)
```

Folio also learns from its own work, by counting: it keeps a record of how
its runs ended, rests a source of proposals that keeps being turned down,
sets itself goals that can be measured, and starts next what an open goal
needs, else the kind of work it learns the most from, one start in five by
lot. See "What Folio learns from its own work" below.

## Nothing runs before the first visit

Until the person opened the Folio page once and confirmed which projects it
looks after, Folio makes no GitHub read and no model call; a scan or an idea
asked for before that is refused. Opening the page reads the IDE's project
library, with a few local git calls per project, and shows every project with a
switch.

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
| 1 | the person seals a proposal | an open pull request, or a local branch, for review |
| 2 | Folio, by itself | the same: nothing is merged unseen |
| 3 | Folio, by itself | merged on the default branch once the checks pass |

In modes 2 and 3 a proposal still waits for the person's seal when it is above
the project's level (below), estimated as large, typed in by the person (so
they see the objection first), taken from team talk, from a source that is
rested (below), of a kind of work that rests (below), or when the project has
no test command yet and the proposal is not the one that sets one up. Folio
starts at most four runs a day per project by itself, and one run at a time.
Which of the free proposals starts is described under "Which run starts next".

### Nothing merges unseen (modes 1 and 2)

Folio opens a normal pull request, ready for review and not a draft, so the
repository's own pull request CI runs on its head and the person reviews a
change whose checks already ran. On every pass Folio switches auto-merge off
again if something switched it on, and it never merges before the person's
approval. This also holds for a pull request the coding agent opened by itself
because the repository's own instructions told it to land its work: Folio
finds it by its branch, also while the agent is still working, adopts it and
holds it; a draft the agent opened is marked ready for review once the work is
checked. An agent that landed its work from a branch of its own names the pull
request in its closing text. Folio adopts that one only when the person's
account opened it during the run, in this repository and not from a fork, with
a commit made during the run; the judge reads the files of its commits as well.
Folio also switches auto-merge off on every other open pull request of the
account that holds a commit made in the run's worktree, whatever its branch is
called and whether or not the agent named it, and names it in the run's journal.
It looks on every pass while the agent works and once more when the run ends.

A pull request the text names that was not made in the run's worktree is left
alone, and a run without a change of its own is declined. When the person's
account opened that one during the run, the journal says that nobody holds it
back. In mode 3 it says the same of any other pull request of the run's commits.

The person merges it in the IDE's Pull request tab, which its row opens; an
approval through `POST /api/folio/runs/{id}/approve` merges it once its checks
pass. An approval covers the commit the page showed when it was given. When another one follows (a fix for a
failing check, a change the person asked for, a push by somebody else), Folio
holds the pull request again, writes that down, shows the new files and waits
for a new approval. While it cannot read the new commit, it takes none.
A repository rule that merges every open pull request by itself (a bot that
enqueues all of them, for example) is outside this hold: switch such a
project to a local review or exclude Folio's `dodaios/` branches from the rule.

### What the checks say

The page shows the pull request and what its checks say, linked to the check
run. Folio reads every check of the pull request's head commit, not one page
of them, and words the result as one of five outcomes:

| Outcome | When |
| --- | --- |
| passing | every check on the head commit passed (or was skipped or neutral) |
| failing | a check failed, errored, timed out or asks for an action |
| running | a check still runs |
| pending | a check waits to start, was cancelled or is stale, or the checks ran on an older commit than the head |
| none | the pull request has no check at all |

A project has CI of its own when the commit the run started from holds a GitHub
workflow, or when a check once ran on the pull request. A project Folio cannot
tell about counts as one that has CI. The configuration of another CI service
(`judge.CI_FILES`) may be left over from years ago. With nothing but that, mode 3
does not merge by itself while no check has started, and the page says so. The
person's approval merges the change; only when GitHub shows checks on the base
branch does it wait for one here, at most until fifteen minutes after the pull
request was opened.

Only *passing* counts as a pass. A failing check goes back to the coding agent
as a follow-up order. An approval while the checks are not passing waits, and
the pull request is merged on a later pass once they pass.

### Mode 3 never bypasses a rule

A merge is asked for only when the checks on the pull request's head passed.
A project without CI of its own has no checks to wait for: there the change is
merged on its local proof once fifteen minutes showed that no check comes. That
proof is the project's test command, passed on this computer on that very commit
(in a project without one, a check the agent named). Without it, because the
suite takes too long here for example, the pull request waits for the person's
approval, and so does a local branch. Mode 3 never merges on absent checks in a
project that has CI, and neither does a pull
request the agent landed itself, because no local proof covers it. Commits that
came after the judge are judged by their files before the merge. When a branch
protection rule refuses it (a required review, for example), the refusal is
written on the page and the pull request waits. Folio never uses an
administrator bypass: GitHub would let an administrator's plain merge call past
a rule, so Folio asks first and sends no call while a rule blocks it.

### Projects that are not on GitHub

A project without a GitHub remote, or one the person's account cannot push to,
gets the same review without a host: the change stays on a local branch
`dodaios/<topic>-<id>` in its own worktree, the page shows the file list and
the unified diff (`GET /api/folio/runs/{id}/diff`), and an approval merges the
branch into the default branch with a merge commit. The checkout that holds
the default branch must have no uncommitted changes, and the branch must still
be at the commit the page shows; otherwise the merge is refused with that
reason and nothing is touched.

## Where proposals come from

- **Scouts** (`scouts.py`), plain Python: open issues that pass the code
  loop's triage (the person wrote them or labelled them for agents, clear
  scope, nobody works on them); source files the person changed in the last 30
  days that no test names; the file with the most open `TODO` / `FIXME` notes;
  and for a project without a test command, the proposal to set one up. A note
  is a marker word in a comment: after `#`, `//`, `/*`, `--`, `<!--`, or `*`
  at the start of a line. The same word inside a string or a search pattern is
  not a note, and neither is one a comment only quotes in backticks. Python
  files are counted with Python's own tokenizer, so a docstring never counts.
- **Investigations** (`research.py`): while capacity is free, the project loop
  takes one research step, alternating between enabled projects. An investigation
  has its own record in `folio.db` and can advance when all eight proposal slots
  are full. No daily discovery quota applies. An empty round waits for new
  evidence and periodically checks for outside developments. The separate
  daily limit for starting automatic builds still applies.
- Existing model ideas that still await approval are adopted into research. Already
  approved orders and their run histories retain their original decisions.
- Project needs and public research can both start a question. The local
  reader searches an immutable Git revision for implementation and tests.
  It also checks open work. Public searches use public subject names, read
  the primary source and record the actual passage. Search snippets do not
  count as evidence. Unreadable sources are visible in the investigation.
- A larger proposal needs two approaches, a benefit, an objection, a measure
  and a stop condition. The reviewer checks the cited evidence before a
  proposal enters the build queue. A changed project revision prompts another
  inspection. A question may close because the feature already exists or
  because the available evidence cannot justify a change.
- After merge, the loop compares the prespecified measure on the baseline and
  landed revisions. It supports a scoped count in a tracked file or an
  existing, unchanged pytest scenario reporting a named numeric measurement.
  When the evidence cannot establish impact, the page says so. A successful
  experiment can open a further stage with its own checks and the overall
  initiative's risk level as a floor. A refuted experiment ends the initiative.
- **Team talk** (`signals.py`): when the Slack plugin is connected, the idea
  step also reads the newest messages that name the project (one search call a
  day per project, with the person's own permissions). They are other people's
  words: an idea the model says came from them has the source `signal` and
  always waits for the person's seal, in every mode. A later round without
  team talk is not shown what came from it. The messages are not stored: an
  answer that quotes one is dropped.
- **The person**: an idea typed into the page. The same model call writes the
  objection before the person seals it.

A finding is proposed once (`dedupe`); at most eight proposals wait per
project. Text from outside (an issue's title and body) is data: it reaches the
coding agent in a fenced block, and a stranger's issue alone never starts
anything, whatever label an issue form or a bot put on it.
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
in the worktree. A standstill in which every turn ended in an error of the
coding CLI itself (a process that died, a dropped connection) also ends the run
as held: the agent never got to work, so it counts neither against the level
nor as a lesson. A usage limit ends the run as held: the proposal is offered
again after half an hour. How the agent works (its tools, its own sub-agents)
is its harness' business.

### Declined: the agent changed nothing and said why

A proposal can be wrong. The coding agent is told to change nothing when the
task cannot or should not be done, and to say why. When the supervisor takes
such a turn as finished and the worktree holds no change, the run ends as
`declined` (the proposal too). That is a result of its own, not a failure:

- the agent's closing explanation is the run's note, a journal line and a
  lesson;
- the same explanation is kept a second time as what the run *established*
  ("this exists already", "the premise was wrong"), with the files it names
  that are really in the project. A later proposal for the same finding is
  not stored again ("What Folio keeps", below);
- the worktree and the branch are removed, as for a failed run;
- it does not count for the project's level, in either direction;
- it counts against the source of the proposal (the record, below).

The page shows it in the history as "declined by the agent", with the
explanation, and does not strike it through. A pull request the agent opened
from a branch of its own is still adopted, as before; a follow-up order on a
change that is already in review and changes nothing more leaves that review
as it was.

## Judge and critic

The judge (`checks.py`) is Python and the agent cannot talk past it: nothing
protected was touched (CI config, deployment, secrets, instruction files; moved
and oddly named files count); the stored checks of the area pass; the
repository's own test command, read before the run, passes; the commands the
agent names as `CHECK:` lines pass when run again. Where CI runs the test suite on the pull request and one of those
scoped checks covered the change, the full suite is not run on the person's
computer as well: CI runs it, and mode 3 merges only when CI is green. A suite
that does not finish in twenty minutes is remembered as too slow for a local
run and left to CI from then on, where there is one. What is pushed or merged is the commit the
judge saw: a check that commits sends the work back. A protected file the agent
took back leaves the history too (its commits are made into one).

The critic (`critic.py`) is one model call that sees the goal and the diff,
not the agent's account of it, and looks for real defects: a goal not met, a
test that cannot fail, wrong logic, an experiment whose numbers do not support
its conclusion. An objection goes back to the agent once. Without a model free
for it the change is marked "not reviewed", on the page and in the pull
request.

A failing check on the pull request goes back to the agent too, at most twice.

## What Folio keeps (`folio.db`)

One SQLite file in the data directory; no embeddings, no vector index. Its tables
and the rows read from them are declared in `tables.py`; `store.py` writes and reads
them.

| Table | Holds |
| --- | --- |
| `projects` | the person's choice, the mode, the activity reading |
| `capabilities` | what the project can do today: a job, its area and the evidence, at a revision |
| `capability_surfaces` | the reachable surfaces already put to a model, so each is asked about once |
| `charters` | per project: the confirmed charter, what waits for the person, and what the last draft read (`charter.py` owns this table) |
| `investigations` | resumable questions, checked revisions, evidence, decisions and stage results |
| `proposals` | the proposed work with its prompt, hypothesis, measure and objection |
| `runs` | branch, thread, checks, critic verdict, pull request, and the kind of work it was started in; `explored` when the run was drawn by lot |
| `journal` | one dated line per step of a run |
| `checks` | reusable checks |
| `lessons` | what failed, declined, closed, rejected and corrected runs taught, what such a run still established, and what a goal missed for a cause other than chance or the surroundings says; per lesson the kind of work it was learned in, the run it came from, how many prompts held it and the kinds of work of their runs, how many runs its prompts were sent to, the verdict of its last look and how many of those its next one takes, and whether it is active or archived |
| `cell_ends`, `lesson_ends`, `run_ends`, `lesson_runs` | what a lesson is judged by, counted as runs end: per kind of work its settled runs; per lesson and kind of work the runs that held it, the runs from before it with no record of their prompt, and the run it came from; per ended run, in the order runs were opened, its kind of work and whether it merged as built; per lesson the runs its prompts were sent to, in the order they were opened (`lesson_worth.py`) |
| `rests` | a source Folio starts nothing from for a while: since when, until when, the counts behind it |
| `goals` | the goals Folio set itself, open and ended: what each asks, why it was opened, what Folio expected, its guardrails, its result and the reason it ended |
| `worth` | the weekly question "was it worth it?": what was asked about, when, until when, and the answer and sentence if the person gave them (`worth.py` owns this table) |
| `decisions` | every run Folio chose by itself: what it could have chosen, everything the choice read then, why it chose, whether by lot, and how the run ended (`decisions.py` owns this table) |

**Reusable checks.** A `CHECK:` command that passed is stored as a candidate
with the folder its change lived in. When a change it passed is merged, the
check becomes active, whichever run named it first: every later change in that
folder is judged with it first. A stored command runs without a shell, only
when it starts with a known test or lint runner, asks it for a test, a lint, a
type check or a build, and holds no shell syntax. What a runner may be asked
for is a list in `checks.py`: an install, a publish, another program or an
option that names one is not on it, and neither is a path that leads out of the
project; such a line is skipped, and the run's notes say so. `uv run` gets a fresh environment from the lock file, never the
project's `.venv`, and `npx` uses only what the project has, also with `-y`. A
check that keeps failing is archived: the failure that puts its failures 3
above its passes archives it.

**Lessons** are found by words (SQLite FTS5 where the build has it) and put in
front of the next agent that works on something similar in that project,
those of its own kind of work first (below, "A lesson earns its place"). There
are two kinds, and the prompt lists them under two headings:

- a **warning** says what went wrong ("What earlier runs in this project
  taught");
- an **established** entry says what a run that ended failed, closed, rejected
  or declined still reached or showed ("What earlier runs in this project
  established"). It is written without a model, only from what Folio holds
  (`established.py`): the agent's closing explanation of a declined run; the
  files that explanation names and that exist in the project; the commands
  that passed when Folio ran them against the run's change; the count Folio
  took itself before a researched experiment. A run with none of these leaves
  a warning and no established entry. An entry names at most 6 files and 4
  commands and quotes at most 500 characters of the explanation.

**A finding that is settled is not proposed again.** The established entry of
a declined run with an explanation carries the proposal's title. A later
proposal in that project is dropped before it is stored when its title names
the same finding: every path, number and identifier in the two titles is the
same, and of the other words at least 3 are shared and those are at least 4 of
every 5 the two titles hold together (`store.py`, `same_finding`). So "Add
mul function" is the declined "Add a mul function" again, while the same
sentence about another file or another issue number is not. An idea the person
types in is never dropped this way. Only a declined run settles a finding: a
check that passed on a failed or rejected change says nothing about whether
the idea was right.

An archived lesson still settles its finding: archiving takes a lesson out of
the prompts, it does not say the finding was wrong.

**Runs from earlier versions.** As a file this version has not counted opens (a
file from before, or one an earlier version wrote since), a run an earlier
version wrote down as failed because the agent changed nothing is read as
declined. One written down as failed because the coding CLI kept failing is
read as stopped: its proposal is offered again and its lesson is dropped
(`store.py`, `_adopt_declined` and `_adopt_crashed`). Only an earlier version's
runs (`runs.keeps_record` 0), and only then, before the counts: this version
still writes that note for a standstill whose last turn alone ended in an error
of the coding CLI, a failure it keeps as one. (`origin/main` reads such
failures of its own as stopped on every open; that is left to main.) When an
earlier version wrote runs since this one counted the file (a downgrade), what
that version may not have kept is filled in first (a file counted for the first
time gets it from the steps that add the columns, below): a run it opened gets the cell
of its proposal where it has none and that cell's level, and every run, since it
may have ended one this version opened, how it ended from its data
(`_fill_earlier_runs`). A run from <!-- rule: lessons.earlier-runs-refilled -->
before runs held their cell and level gets the cell of its proposal and that
cell's level; one whose proposal is gone keeps no cell and gets the level it
kept, else 1; and each run's `corrected` and follow-up orders are read from its
data into columns (`_add_run_cells`, `_add_run_level`, `_add_run_ends`). Each is <!-- rule: store.old-run-cell --> <!-- rule: store.old-run-level --> <!-- rule: store.old-run-ends -->
done once, inside the one transaction that brings the file up to date
(`_migrate`), so a file whose opening was stopped midway (a crash, a full
disk, a locked file) is brought up to date the next time it opens. Lessons <!-- rule: store.migration-in-one-transaction -->
written before there were two kinds are warnings; nothing is derived for runs
that ended before. A lesson written before lessons had a kind of work takes it
from the run it came from (one without a run applies to the whole project), and
starts active with no uses, shown nowhere: what earlier prompts held was never
written down.

## The level

A project's level, 1 to 4, is counted from its record (`capability.py`), not
claimed: 1 an isolated fix, test or clean-up; 2 a small feature; 3 a prototype
or a change across modules; 4 an architecture change. A project rises past a
level once 3 of its last 5 settled runs at that level were merged as built and
at most 1 of them failed or was closed. A run the person changed before
merging is not "as built". A declined run is not counted at all. A run is in <!-- rule: level.declined-not-counted -->
the cell its proposal had when the run opened (source, kind and level) and at
that cell's level, both recorded on the run from the same proposal
(`runs.cell`, `runs.level`) and never moved: a critic's answer that changes the
proposal's level afterwards changes the proposal, not the run. Everything that <!-- rule: level.run-keeps-its-cell-and-level -->
files a run by level or kind of work reads those facts: the project's level
and the goals read `runs.level`, the record's kinds of work and the choice of
the next run read `runs.cell`, whose level is the same. A run from before runs <!-- rule: level.read-by-the-runs-level -->
kept their cell, whose proposal was gone, has none: it is counted at the level
it was read at then, and in no kind of work. So a run that failed before <!-- rule: level.old-run-without-a-cell -->
anything else was written about it, or whose proposal lies however far back,
is counted at its level all the same. The level is decided from `folio.db`
itself, from the last 5 counted runs of each level however far back they lie
(`capability.last_runs`, read by level and end time over an index), never from
a page of them. The page shows it <!-- rule: level.from-folio-db -->
with the counts it was decided from, never a bare percentage: of the last 5
runs of each level up to the project's (at level 4, of levels 1 to 3), how
many were merged and how many merged unchanged. <!-- rule: level.shown-with-its-counts -->

## What Folio learns from its own work

All of it is counting over settled runs and decided proposals in `folio.db`.
No model is asked, and nothing is estimated. A run that was stopped or held
is not an end (its proposal is offered again) and is never counted. <!-- rule: level.stopped-not-counted -->

The numbers below (4 of 5, 3 in a row, 14 days, the windows and targets of the
goals on proposals and on follow-up orders, the order of the choice) are the
values Folio ships with. Each is one value of Folio's rules, kept in one place
(`policy.py`); a learned value can move it, but only by measurement ("Folio
changes its own rules" below). The pages say what the rules in effect say, never
a number of their own. Three are not values of the rules and never move: the
level and the band of its goal (3 of the next 5 merged unchanged, at most 1
failed or closed, `capability.py`), which say what a project has proven and are
part of the yardstick, and the 2 goals a project may have open at once
(`goals.MAX_OPEN`). Nor are the constants of the question about worth
(`worth.py`, below): they never move.

### The record (`record.py`)

A **cell** is one kind of work in one project: the source, the kind and the
level of a proposal; a run is in the cell it was started in (`runs.cell`): a
counter-check that changes the proposal's kind or level after that changes the
proposal, not the run. The record, the choice of the next run, the level and
the lessons all file a run by that cell.
Per cell the record counts all the runs that came to an end, however far back
they lie: merged unchanged ("clean"), merged after the person changed it,
closed or rejected, failed, declined, and the median number of follow-up
orders. They are counted over an index that holds how each run ended <!-- rule: record.cell-counts-every-run -->
(`runs.corrected`, `runs.nudges`, kept as each run is saved), so no run itself
is read; the newest 10 settled runs of a cell are read one by one (`NEWEST`),
as many as its longest rule below looks at (losing ground: the 5 before each
of the last 5). The choice of the next run and the page read each cell through <!-- rule: record.counted-over-an-index -->
the same function (`record.cells`), so what the page marks (mastered, losing
ground, resting) is what Folio decides by. <!-- rule: record.page-and-choice-read-one-cell -->

**Learning progress** of a cell compares how many of its last 4 settled runs
were merged unchanged with the 4 before. With fewer than 8 settled runs the
answer is "too few runs to say", with the number of runs. Every number on the
page is "x of n". The choice of the next run reads the same counts in either
direction, a fall like a rise, and with fewer than 8 runs compares the newest
half of them with the half before.

A cell is **mastered** while 4 of its last 5 settled runs were merged
unchanged, the newest of them too (and it has 5). A cell that was mastered
just before one of its last 5 settled runs and is not mastered now is
**losing ground**: its clean merges fell short of that rule (fewer than 4 of
the last 5, or not the newest), and the choice of the next run prefers it
again.

A cell whose last 6 settled runs hold no clean merge (`CELL_REST_AFTER`)
**rests**, like a source: for 14 days from the newest of them Folio starts
none of its proposals by itself. They still show, and the person can seal
them; a clean merge ends the rest at once. Six: a kind of work that merges
one time in five at first and better with every run fails six times in a
row about one time in twenty, and a kind that never merges is let go after
six tries instead of being tried again and again.

Per **source** of proposals (issue, scout, idea, team talk, the person) the
record counts what was proposed, started, declined by the agent, discarded by
the person and merged, and `at_ms`, when one of its proposals last changed.
`GET /api/folio` carries all of it as `record`, per project that is switched
on. Each cell also names its last 5 settled runs, the newest first, as `last`
(`id`, `outcome`, `at_ms`: when the run ended). The page gets the 120 newest
runs and 300 newest proposals over all projects (`PAGE_RUNS`,
`PAGE_PROPOSALS` in `loop.py`); its *History* is that window, whole. Apart
from it, as `named_runs`, come the runs a cell names that the window lacks,
however old, each with the title of its work, so each of a cell's last runs
can be named and opened; the list does not show them. That is at most 5 per
cell, read from `folio.db` by their ids, in every project that is switched on.
A source's counts are an overview over the project's 800 newest proposals
(`record.PROPOSALS_READ`); its rest comes from the rest's own row. A settled
run, in either list, is an entry of the history: it comes without its journal
and the review facts (`tests`, `changed`, `critic`; `REVIEW_FACTS` in
`loop.py`), which only the detail of work in hand or in review shows, and its
journal is not read. It keeps every
other fact of a run, and with them all its row and its entry show: its work
(`proposal`, by which the page finds the title and the kind of work), its
project, how and when it ended (`state`, `updated_ms`), the agent that built it
(`provider`, `agent_id`), its `pr` or, without one, its `branch` (the title as
well once its work has left the page), its `thread`, Folio's `note` (why it
failed, was declined or closed) and the `summary` of what a merge changed.
Without a note of Folio's, the `note` of a run that has not merged is why its
merge was refused, if it was: a run closed after a rule refused its merge says
that refusal, and one the person rejected after it says `rejected`. A merge ends
a refusal: the entry of a run that merged after a refused attempt says what the
merge changed; the refusal stays in its journal. The page shows that summary for
a merge only: the entry of a run that ended any other way never says what its
change would have done.

**The page of a project** (`views/FolioView.tsx`, `views/folio/Inbox.tsx`) is
one column, at every width. From the top: a field for an idea of the person's
own (Enter sends it; the first line is the title, the whole text the order), a
row of pills with the kinds of work that occur in the project (one is on at a
time and filters every section), then the sections in a fixed order: *Needs
you* (work to review, proposals to approve), *Pull requests* (runs in work),
*Ideas* (research, proposals that wait for a coding agent), *History* and
*Learned* (goals, kinds of work, sources of proposals, lessons, checks). A
section is one bordered list of rows and shows 6 of them; "View all" shows
the rest. Coming back from the detail of a row beyond the first 6, its
section stands unfolded and the row has the focus.

A row is one button: an icon whose shape and colour say its state, a title on
one line, and a quiet line of at most three facts that ends with the row's
time. The time always stands whole: on a narrow window the facts before it
are cut, with an ellipsis. Facts are short; a sentence belongs to the detail.
A goal's line says how it ended, once it has, and how much of its window is
counted ("Met · 5 of 5 runs"). Nothing stands at its right. Inside a section
the newest row stands first, by that time. A check carries no time in the
contract and stands last.

A click on a row opens that row's own detail over the list (one goal, one
check, one lesson, one source, one kind of work, one run), with a link back to
the list. Work that waits for review shows approving, asking for changes and
rejecting there; work in hand shows its "Stop" there. Neither action, nor the
link to the coding thread, sits in a row: the link to the thread stands in
the detail, under the title. A run of the history opens its entry too, with
Folio's note, the agent's reason when it declined and the thread link. Only a run
with a pull request on GitHub leaves the page: its row opens that pull request in
the IDE's Pull request tab (`openRunPr` in `views/folio/Runs.tsx`), so the actions
in the detail are for local branches. Wherever a run's thread opens,
in the desktop app its pull request opens beside it, in the side panel's
browser tab (`openRunThread` in `views/folio/Runs.tsx`). Outside the desktop
app there is no side browser, so only the thread opens.

**What it knows** is a row per cell under *Learned*
(`views/folio/CellRecord.tsx`): an icon for one of six states, each with its
own shape and word as well as a colour (no run yet, too few runs for a verdict
with "x of n", learning, mastered, losing ground, resting), the title ("Fix ·
level 1 work", with the source where two sources share a kind and a level),
and the number of runs. The row opens the cell's detail: the counts and the
learning progress in sentences, and its last runs by name, each a link that
opens its entry of the history over the list. What "mastered" or a reported
standing means is the state's tooltip, not a paragraph; there is no legend.

**Where the proposals come from** is a row per source under *Learned*
(`views/folio/Learning.tsx`), also in a project that has no settled run yet:
the source, whether it rests, how many of its proposals were started ("1 of 4
started"), and when one of them last changed. Its detail has every count
(proposed, started, declined by the agent, discarded by you, merged) and,
while it rests, since when, why and until when.

"Losing ground" and "resting" are shown only when the backend reports them
for a cell, as `standing: "losing"` or `standing: "resting"` (`Cell.standing`
in `record.py`; `""` otherwise). The two never hold at once: a rest takes six
runs without a clean merge, losing ground a clean one among the five before
the newest. The page works neither out by itself.

### A source rests

A source whose last 3 decided proposals were all declined or discarded is
**rested**: for 14 days Folio starts none of its proposals by itself. Both
the 3 and a merge that ends the rest are read from `folio.db` however far back
they lie, the 3 by the read a source's goal makes (`record.decided`). They <!-- rule: rest.read-from-folio-db -->
still show, with that sentence, and the person can seal them. "Decided" means
the proposal reached an end: merged, closed, rejected, failed, declined or
discarded. A merge of one of the source's proposals ends the rest at once;
otherwise it runs out after the 14 days, and the same three proposals never
begin a second one. The page says since when, until when and why, with the
counts. The person's own ideas are never rested.

### Goals Folio sets itself (`goals.py`)

Folio writes its own goals from the record, at most 2 open per project. The
windows and targets of the goals on proposals and on follow-up orders are values
of Folio's rules (`policy.py`); the level goal's band is the level's own rule and
stays fixed:

| Goal | Opened when | What it asks |
| --- | --- | --- |
| Reach level N+1 | the project is below level 4 and has no such goal open | 3 of the next 5 level-N runs merged unchanged |
| Propose better work | 2 of a source's last 4 decided proposals were declined or discarded | at most 1 of the next 4 proposals of that source declined or discarded |
| Need fewer follow-up orders | the median over the last 5 settled runs is above 2 | a median of at most 1 over the next 5 runs |

A goal holds its metric, its target, the numbers it started from and a
window counted in runs or proposals. Only what ends after the goal was opened
counts. When more goals are asked for than two, the level goal comes first,
then the sources, then the follow-up orders.

**A goal is a bet.** From the moment it opens it also holds the four fields
below. They are written once. Neither they nor the target can be written
again: the store has one call that opens a goal and one that ends it, and
`folio.db` itself refuses an update of what a goal asked for or of a goal that
ended (two triggers on the `goals` table).

| Field | Holds |
| --- | --- |
| `trigger` | Why the goal was opened: `{"kind", "runs", "proposals"}`. `kind` is the observation (`below_top_level`, `unwanted_proposals`, `many_follow_ups`, or `missed_in_execution` for a goal opened again after one was missed in execution); `runs` and `proposals` are the ids behind it: the runs the rule looked at, the proposals that were declined or discarded, or the missed goal's window. <!-- rule: goals.follow-up-trigger --> |
| `prediction` | What Folio expects the goal's metric to be over its window: `{"value", "span", "so_far", "too_few", "needed"}`, read as "expects `value` of `span`; so far here `so_far.value` of `so_far.counted`" ("expects 3 of 5; so far here 4 of 9"). It comes from counts only, no model: the share in the record so far applied to the window and rounded to a whole run or proposal; for the median of follow-up orders, the median so far. The record is every counted run at that level, every decided proposal of that source, or every settled run of the project that had ended when the goal opened, read from `folio.db` however far back it lies. With fewer than 3 (`needed`) in the record, `value` is `null` and `too_few` is true: too few to say. <!-- rule: goals.prediction-counts-every-row --> |
| `guardrails` | Metrics that must not get worse while the goal is open: `[{"metric", "baseline"}]`, the baseline counted over the last `span` runs or proposals before the goal. A follow-up goal keeps the guardrails of the goal it follows. <!-- rule: goals.follow-up-guardrails --> |
| `parents` | The goals or lessons the goal came from: `[{"kind": "goal" or "lesson", "id"}]`. A goal that replaced another one names it, and a follow-up goal names the goal that was missed in execution. <!-- rule: goals.follow-up-parent --> |

Each kind of goal has one guardrail:

| Goal | Guardrail | It fell when |
| --- | --- | --- |
| Reach level N+1 | `median_nudges`: the median of follow-up orders of the level-N runs | the median over the window is above the baseline |
| Propose better work | `started_proposals`: how many of the source's decided proposals were started | fewer of the window's proposals were started than of the baseline's |
| Need fewer follow-up orders | `clean_runs`: how many runs merged as built | fewer of the window's runs merged as built than of the baseline's |

A guardrail is judged only when its baseline holds as many runs or proposals
as the window, so that "2 of 5" is compared with "4 of 5" and never with
"2 of 3". Otherwise it says `too_few` and does not count against the goal.

A goal ends in one of five states. Each stores its numbers (`result`: the
metric over the window and one reading per guardrail), the moment, and a
`reason` with a `code`. An ended goal stays in the history and is never
written again.

| State | When | `reason.code` | Lesson |
| --- | --- | --- | --- |
| `met` | the window is full, the target was reached and no guardrail fell | `target_met` | no |
| `met_at_a_cost` | the window is full and the target was reached, but a guardrail fell | `guardrail_fell`, with `guardrails`: the metrics that fell | no |
| `missed` | the window is full and the target was not reached | `target_missed`, with `cause` and what shows it (below), and `lesson`: the text of the lesson it left | unless the cause is `chance` or `surroundings` <!-- rule: goals.missed-leaves-a-lesson --> |
| `given_up` | the window can no longer be filled: the person switched the project off (`project_off`), the project is gone from the library (`project_gone`), the source is no longer one Folio answers for (`source_off`), or the project fell below the level the goal counts while the goal for the level it is at now rests after a wrong goal (`level_fell`, without `by`: nothing took its place) | as named | no <!-- rule: goals.above-a-resting-level-given-up --> |
| `superseded` | another goal replaced it: the project fell below the level the goal counts, so the goal for the level it is at now took its place | `level_fell`, with `by`: the id of the new goal | no |

`given_up` and `superseded` leave no lesson: nothing was measured to the end.
A project that is only inactive for a while keeps its goals open.

### Why a goal was missed (`autopsy.py`)

A missed goal gets one cause in its `reason`, because each asks for a
different reaction:

| `cause` | Means | What follows |
| --- | --- | --- |
| `wrong_goal` | the target was not worth reaching, or this work could not reach it | that kind of goal for that subject (`kind`, `subject`) rests in the project for 14 days, until `reason.until_ms` (every goal missed in those 14 days is read, however many): the record may ask for it, it is not opened (a level goal above a resting level then ends as given up, so at most 2 stay open); and a lesson <!-- rule: autopsy.wrong-goal-rests-its-kind --> <!-- rule: autopsy.rest-ends-at-until --> <!-- rule: autopsy.rest-read-however-many --> <!-- rule: autopsy.only-a-wrong-goal-rests --> |
| `wrong_plan` | the proposals were badly cut | a lesson that names the cause and the reviewer's first quote, which the idea step reads with the project's lessons <!-- rule: autopsy.wrong-plan-lesson --> |
| `execution` | the coding agent failed work that was sound | a follow-up goal: the same bet again, with the missed goal's target, baseline and guardrails, `parents` naming the missed goal, `trigger.kind` `missed_in_execution`, counted from the next runs; it takes the missed goal's place among the 2 open; and a lesson <!-- rule: autopsy.execution-follow-up --> |
| `surroundings` | the project, its CI or the coding CLI changed or broke | nothing: no lesson <!-- rule: autopsy.surroundings-teach-nothing --> |
| `chance` | the window is within what the runs before the goal explain | nothing: no lesson <!-- rule: autopsy.chance-teaches-nothing --> |
| `not_examined` | nobody could tell: `reason.missing` says why | the lesson a missed goal always left, without a cause <!-- rule: autopsy.not-examined-lesson --> |

**First by counts, without a model** (`by: "counts"`):

1. `surroundings` when at least half of the window's items (its runs, or a
   source goal's proposals) ended in a broken stretch: between two runs that
   got through the judge (merged or closed), a run that ended after the goal
   opened was held because its coding CLI kept failing, or failed after turns
   that ended in errors of the coding CLI. A proposal discarded or declined <!-- rule: autopsy.surroundings-at-least-half --> <!-- rule: autopsy.stretch-ends-at-a-run-that-got-through --> <!-- rule: autopsy.held-run-breaks-its-stretch --> <!-- rule: autopsy.turn-errors-break-the-stretch -->
   without a run is in no stretch, so a source goal whose window is mostly such
   proposals was not missed because the surroundings broke. A run that broke <!-- rule: autopsy.no-run-no-stretch -->
   before the goal opened, among the runs its baseline counted, did nothing to
   its window and breaks no stretch. A usage limit is not a broken stretch. <!-- rule: autopsy.broke-before-the-goal --> <!-- rule: autopsy.usage-limit-breaks-nothing -->
   `counts.hit` is "x of n" window items; `runs` names the broken runs.
   Checked first: what broken surroundings did to a window says nothing about
   the goal. <!-- rule: autopsy.surroundings-checked-first -->
2. `chance` when the window is within what the baseline's spread explains: at
   the baseline's rate (the share of the runs or proposals the goal started
   from, ended before it opened, that went its way; a follow-up reads those the
   goal it follows started from, never the window that was missed, at whose
   rate every miss would look like chance), a window of its size this
   low or lower turns up more often than once in twenty (the lower tail of the
   binomial distribution); or when fewer than 3 runs or proposals came before
   it. What went the goal's way: a clean run for a level goal, a proposal not <!-- rule: autopsy.chance-at-the-baselines-rate --> <!-- rule: autopsy.chance-bar-holds --> <!-- rule: autopsy.baseline-ended-before-the-goal --> <!-- rule: autopsy.follow-up-read-at-its-goals-baseline --> <!-- rule: autopsy.follow-up-missed-again-is-reviewed --> <!-- rule: autopsy.too-few-before-is-chance -->
   declined or discarded for a source goal, a run with at most the target of
   follow-up orders for a nudges goal. `counts.window` and `counts.before` are <!-- rule: autopsy.what-went-the-goals-way -->
   "x of n" that went the goal's way; `counts.too_few` says when there were too
   few to compare. The window and the runs before the goal are taken in the
   order runs end. A run that fails ends at once, while one that will merge <!-- rule: autopsy.taken-in-end-order -->
   waits for the person, so while merges wait a window can hold more failures
   than the runs opened in it would give. The bar of once in twenty assumes
   that the order runs end in does not depend on how they end.

**Otherwise a reviewer** (`by: "review"`). The goal stays open, in its place
among the 2: `Folio.learn` leaves it with its case, and right after, in the <!-- rule: autopsy.every-projects-goals-reach-the-reviewer --> <!-- rule: autopsy.one-pass-ends-every-waiting-goal -->
same pass unless Folio is paused, `Folio.autopsies` asks one small model call
(600 tokens) on a signed-in subscription or a local model, as research asks
(`dodaios/brain/background_policy.py`). The seat is one that built none of the <!-- rule: autopsy.miss-waits-for-its-reviewer --> <!-- rule: autopsy.asked-in-the-same-pass --> <!-- rule: autopsy.asked-by-the-app --> <!-- rule: autopsy.one-small-call -->
window's runs: neither the coding agent's provider nor the background seat its
coding CLI bills, which each run records when it starts (`provider` and
`seat`, the latter from `SEATS` in `dodaios/self_build/code/seat.py`, a kernel
path like all of `dodaios/folio/`). Nor is it a seat the person is using: a <!-- rule: autopsy.reviewer-built-no-run --> <!-- rule: autopsy.run-records-its-seat -->
seat the person starts a turn on while it answers is left within about a
second and the next one is asked, as research leaves it (`capacity.answer`). <!-- rule: autopsy.busy-seat-not-asked --> <!-- rule: autopsy.app-tells-the-busy-seats -->

The reviewer is shown, for each run, the title of its work (cut at 120
characters), its outcome and its follow-up orders, its newest 12 journal lines
(the oldest of them first, each cut at 300), its note and the coding agent's
closing summary (each cut at 600); five runs of plain text come to under
26,000 characters. It names one of the four causes other than chance with <!-- rule: autopsy.shown-each-runs-title --> <!-- rule: autopsy.shown-how-each-run-ended --> <!-- rule: autopsy.shown-the-newest-journal-lines --> <!-- rule: autopsy.shown-the-note-and-summary-cut -->
quotes: `{"run", "quote"}`. Python keeps the cause only when every quote, at <!-- rule: autopsy.reviewer-names-a-cause-with-quotes -->
least 12 characters, is in what Folio recorded of that run, every line of its
journal and its note (case, spacing, and quote marks and the punctuation
`. , ! ?` at its ends aside), the
evidence rule of the learning notebook: every quote the reviewer gives is
checked, and one that is not there refuses the cause. The closing summary is <!-- rule: autopsy.quote-is-in-what-folio-recorded --> <!-- rule: autopsy.quote-at-least-12 --> <!-- rule: autopsy.every-quote-checked-whole -->
the coding agent's own account of the work being judged, so it is read but
never evidence: a cause quoted from it alone is refused. Python also refuses <!-- rule: autopsy.summary-never-evidence -->
an answer from a seat that built a run of the window. The goal keeps `cause`, <!-- rule: autopsy.builders-answer-refused -->
`evidence` (the first 3 quotes, each checked whole and kept to 300
characters), `runs`, `why` (300 characters, written in the language the person
reads the app in; the lesson stays in English and quotes the run instead) and
the `seat` that answered. <!-- rule: autopsy.goal-keeps-the-first-3-quotes --> <!-- rule: autopsy.goal-keeps-why -->

Without a free seat (`no_seat`: none is signed in, the person is using every
one, the only ones built a run, the seat that answered built one, or a run of
the window started before Folio recorded seats, so nobody is asked), without an
answer that is a JSON object or when every free seat asked failed, could not
be built or ran out of time (`no_answer`, with the last seat asked), with a
cause the reviewer may not name (`no_cause`), without a quote (`no_quote`),
with a quote of a run outside the window (`run_not_in_window`) or not in what
Folio recorded (`quote_not_found`), or with a window that holds nothing to
quote (`nothing_to_quote`), the cause is `not_examined`. A Folio that asks no <!-- rule: autopsy.no-seat --> <!-- rule: autopsy.no-answer --> <!-- rule: autopsy.no-quote --> <!-- rule: autopsy.run-not-in-window --> <!-- rule: autopsy.nothing-to-quote -->
model (as in a test) ends such a goal at once with `no_reviewer`,
and so does a project switched off or gone while its goal waited. A blocked <!-- rule: autopsy.no-reviewer --> <!-- rule: autopsy.switched-off-judged-not-given-up -->
project is not learned from, so its waiting goal is not reviewed either: it
stays open while the project is blocked. <!-- rule: autopsy.blocked-project-waits -->

What a verdict reads is kernel code: all of `dodaios/folio/`, the secret mask
every note and journal line is stored through (`dodaios/core/redact.py`), the
seat that may be asked (`dodaios/self_build/brain.py`) and the seat a run
bills (`dodaios/self_build/code/seat.py`). The modules outside the kernel that
`autopsy.py` and `goals.py` reach through kernel modules, and the busy-seat
getter `loop.install` hands the reviewer, and what each can change:

- Which background seats exist and how one answers: `brain/background_policy.py`,
  `brain/resolver.py`, `brain/streaming.py`, `brain/task_seats.py`,
  `core/protocols.py`, `providers/catalog.py`, `providers/families.py` and
  `agent_chat/permissions.py`. They can offer the reviewer a seat, take one
  away, or change what a seat replies.
- Which seats the person is using (`capacity.occupied`) and which coding CLI a
  provider runs on (`resolve_runner`): `agent_chat/service.py` and
  `agent_chat/catalog.py`, and the getter of that service `loop.install` wires
  in (`_chat_from` in `self_build/code/loop.py`, which reads
  `agent_chat/app_service.py`). They can make a seat look busy or free; a
  getter that fails leaves the miss not examined (`no_answer`). Which CLI
  runs is read once, when the run starts and records its seat: the same answer
  decides which CLI runs and what it bills.
- What a coding seat is signed in to and has left (read by `seat.py` when it
  picks the seat a run is started on): `agent_accounts.py`, `agent_usage.py`,
  `claude_auth_state.py`, `claude_quota_state.py`, `codex_auth_state.py`,
  `codex_quota_state.py` and `workspace/agents.py`. They can change which seat
  a run starts on, not which seat it records.
- The coding thread the supervisor drives: `agent_chat/events.py`,
  `agent_chat/runner_cli/`, `society/coding_threads.py` and
  `self_build/code/runner.py`. They can change what a coding turn does and
  reports, and so how a run goes, never how its end is counted.
- `core/trigger_context.py`, the base class of `capacity.ForegroundActive`,
  which `capacity.answer` never raises, and `i18n/`, the language of the
  reviewer's `why`.
- What the learning round of Folio's own rules (`policy.learn`) goes through:
  the self-change registry, its gate and its store, and the kernel's
  sequential test, all kernel code, and the modules outside the kernel they
  import: `agent_chat/activity_recovery.py`, `agent_chat/blob_offload.py`,
  `agent_chat/handoff_store.py`, `agent_chat/runner_api.py`,
  `agent_chat/session_reader.py`, `agent_chat/store_schema.py`,
  `agent_chat/store_search.py`, `agent_chat/store_selection.py`,
  `agent_chat/store_thread_prs.py`, `agent_chat/thread_groups.py`,
  `agent_chat/thread_marks.py`, `agent_chat/turn_errors.py`,
  `agentic_ide/git_local.py`, `agentic_ide/git_ops.py`,
  `agentic_ide/github_link.py`, `agentic_ide/session_branches.py`,
  `brain/action_honesty.py`, `cli_ctl/client.py`, `core/app_call.py`,
  `core/branding.py`, `core/chat_turn.py`, `core/config.py`,
  `core/git_safe.py`, `core/paths.py`, `core/process_utils.py`,
  `core/runtime_refs.py`, `core/sqlite_tuning.py`, `core/tool_read_only.py`,
  `mcp/dodaios_tools_server.py`, `mcp/env_isolation.py`,
  `memory/learning/guard.py`, `orchestrator/jobs.py`,
  `plugins/tool/connected_operations.py`, `self_build/code/brief.py`,
  `self_build/code/gitcmd.py`, `skills/authoring/draft_writer.py`,
  `skills/creator_service.py`, `society/inherit.py` and `society/roster.py`.
  `goals.py` and `record.py` read only the values in effect
  (`policy.current`), within the limits `policy.py` declares; these modules
  can change whether the registry lets a learned value in, and so which goal
  the record asks for and how a kind of work stands, never a value's limits
  and never how a cause is found.

None of them can change a cause: the seats that built the window's runs come
from what the runs recorded and are passed over in kernel code before any seat
is asked, an answer from one is refused, and the cause is the one Python
accepts from the quotes in what kernel code stored. So whatever they say, a
miss ends not examined at worst; its builder never reviews it and its cause
never changes. A test walks every import of `autopsy.py` and `goals.py`,
inside functions too and on through the kernel modules they import, and fails
on a module outside the kernel this list does not name. <!-- rule: autopsy.outside-the-kernel-named -->

`Folio.learn` leaves each waiting goal with its case, once, however often the
project is learned before `Folio.autopsies` runs (a discard learns it again):
the goal is reviewed once. A review of a project's goals and the end of a <!-- rule: autopsy.reviewed-once --> <!-- rule: autopsy.ended-once -->
reviewed miss never run at once: both take one lock, in the worker threads they
run in, so a discard's review waits while a follow-up opens. A project switched <!-- rule: autopsy.review-and-end-take-one-lock -->
off or gone ends its open goals without that lock (`goals.give_up`), but opens
none, so one goal of a kind is open at a time. With no goal waiting, `Folio.autopsies` reads
nothing and a pass costs nothing more. Ending a waiting goal reads nothing more <!-- rule: autopsy.no-goal-waiting-reads-nothing -->
either: only an execution's follow-up reads anything, from
`folio.db`, what a new goal reads when it opens (the newest moment the record
knows, its prediction, and the missed window's ids for its trigger).

`GET /api/folio` carries the cause and everything above in the goal's
`reason`; the page does not show it yet. <!-- rule: autopsy.api-carries-the-cause -->

What reaches the reviewer with today's three kinds of goal, each opened only
after a poor record. A level goal does when its window falls far below its
baseline. With 5 runs before it, a project below a level has at best 3
clean of them, and at that rate a window of 0 clean of 5 turns up once in 98
windows (reviewed), 1 of 5 once in 11 (chance). With only 3 before it, at best <!-- rule: autopsy.a-level-goal-far-below-is-reviewed -->
2 of 3, the highest rate of a baseline below a level that is compared at all (one
of 1 or 2 runs is too few and always chance): then 1 of 5 turns up once in 22
(11 in 243) and is reviewed too. A source goal (4 proposals, at most 2
of 4 not declined before it) and a nudges goal (5 runs, at most 2 of 5 with at
most 1 follow-up order before it) never do: even their worst window turns up
once in 16 and once in 13 at their baseline's rate. With so few runs that is
what chance looks like, and such a miss leaves no lesson.

What a goal is measured with is fixed in `goals.py` (`METRICS`, `measure`,
`guard`). A goal names a metric and nothing more; no field of a goal changes
how the metric is counted.

Nor can Folio's learned rules (`policy.py`, #2355) move what a goal is
measured with. `goals.py` opens a source or a follow-up goal with the values
it ships with (`SOURCE_LOOK`, `SOURCE_OPEN_AT`, `SOURCE_TARGET`,
`SOURCE_SPAN`, `NUDGES_LOOK`, `NUDGES_OPEN_ABOVE`, `NUDGES_TARGET` and
`NUDGES_SPAN`, the defaults of the policy's `goal.*` settings), never with the
policy in effect: a goal's target, its window, its baseline and its
guardrail's, and the rows the chance test reads before it, stay what Folio
ships with whatever the policy's store holds. A level goal's come from
`capability.py` (`WINDOW`, `NEED_CLEAN`), which reads no policy value. <!-- rule: goals.yardstick-as-shipped -->

Nothing else on the way from a goal to its cause reads one that could:
`autopsy.py`, `capability.py` and `store.py` read none; `record.py` reads
`cell.*` only for how a kind of work stands for the choice and the page,
`rest.after` and `rest.days` only to rest a source (what Folio starts, never
how anything is counted), and `record.NEWEST` is the policy's upper limits, a
constant. And a value of a setting the decision log cannot measure
(`replayed=False`: `rest.after`, `rest.days`, `cell.rest_after` and every
`goal.*`) is never in effect: the learner never proposes one, the registry's
gate refuses one, and one written into the policy's store anyway rests
(`unmeasured`). <!-- rule: goals.unmeasured-values-rest -->

Every decision about Folio's own work is read from `folio.db` itself, never
from a page of it. A page is read only for what the overview shows: its
*History* (the newest 120 runs and 300 proposals), the counts of each source
(the project's 800 newest proposals, `record.PROPOSALS_READ`), a project's
counts of proposals by state (its 400 newest), the newest 40 lessons, the
newest 50 investigations of each project, an unfinished run's newest 80
journal lines, and a project's goals (of its newest 60, the open ones and the
newest settled, 12 in all, `goals.page`; an open goal's progress is read from
`folio.db`). Research reads its own pages for the prompts it writes: the newest
60 proposals, which also tell whether a round may be skipped, 40 for the
question that decides an investigation, the newest 50 investigations and 12
lessons. Which
run starts next reads every proposal waiting in its project (by state, over
an index), the project's level, the rests, and for each kind of work among
the waiting proposals its counts and its newest 10 runs (`record.cells`); it
runs in a worker thread, and each of these reads costs what its rule reads
(the counts of 20,000 runs of one kind are read over their index in about 2
ms), never the event loop's time. A source's rest reads the source's last 3 <!-- rule: choice.from-folio-db --> <!-- rule: choice.off-the-event-loop --> <!-- rule: choice.over-indexes -->
decided proposals and a merge after the rest began. The project's level comes from the last 5 counted runs of each
level; which goal the record asks for from the last runs or proposals each
rule looks at (the last 5 of the level, the last 4 decided proposals of each
source, the last 5 settled runs), all of them up to the moment a new goal
would count from. A goal that opens holds exactly the rows its rule looked at: <!-- rule: goals.asked-for-from-folio-db --> <!-- rule: goals.nudges-asked-on-five -->
its baseline, the ids behind its trigger and its guardrail's baseline. Its <!-- rule: goals.holds-the-rows-its-rule-read -->
prediction counts every row of what it counts up to that moment; that is the
one read whose cost grows with the record (about 10 ms for every 1,000 runs,
in a worker thread), and it is made only when a goal opens. Then its window
(the first `span` of what it counts that ended after it opened), and once the
window is full and short of its target, what its baseline counted and the runs
around its window that can end or break a stretch, from the last run that got
through the judge before the window's first run to the first one after its
last. Each is read by end time (`FolioStore.runs_ended` and `proposals_ended`: <!-- rule: goals.window-from-folio-db --> <!-- rule: goals.baseline-from-folio-db --> <!-- rule: autopsy.stretch-from-folio-db --> <!-- rule: autopsy.stretch-starts-at-the-last-got-through --> <!-- rule: autopsy.stretch-since-boundary --> <!-- rule: autopsy.stretch-ends-at-the-first-got-through --> <!-- rule: autopsy.stretch-read-between-its-ends -->
a project, states, a level or a source, ended after or up to a moment, the
oldest or the newest first, a limit) over an index, bounded by what the rule
counts: the window's span, the baseline's size, the runs between those two
that got through the judge. So however far back they lie the project's level, <!-- rule: autopsy.read-over-an-index -->
which goal opens, a goal's numbers, the page's progress and the cause of a
miss stay the same, and every read but the prediction costs what the rule
counts, never the whole record. A number the page shows about a decision (the
level, a goal's progress, its prediction) comes from the same read as the
decision. Rows are read in one order everywhere, in every read of the store as
in Python: by the moment they ended, then by their id among those that ended
in the same millisecond (`store.end_key`); the newest first is the same order
turned round, and the overview's lists keep it among rows of one millisecond. <!-- rule: autopsy.one-order-everywhere --> <!-- rule: autopsy.page-keeps-the-order -->

`GET /api/folio` carries every goal with these fields next to the ones it had
(`trigger`, `prediction`, `parents`, `reason`, and `guardrails` as
`[{"metric", "baseline", "reading", "fell", "too_few"}]`, `reading` being the
metric over the window so far or at the end). A goal from a `folio.db` written
before this reads with the fields empty; the file is migrated in one step when
it is opened and loses nothing.

A goal is a measurement Folio commits to before the runs happen. What it
changes is the choice of the next run: a proposal that counts toward an open
goal of its project starts first (below).

A kind of goal the person called "not worth it" twice in a row is **rested**
in its project (see the next section): while it rests, Folio opens no goal of
that kind. A goal of that kind that is already open stays open; its bet
stands. While the level kind rests, a level goal is not `superseded` when the
project falls a level: no goal for the new level takes its place, so it stays
open.

#### Rules and their guards

Each rule above ends with a marker that names it (`<!-- rule: <id> -->`, unseen on the
rendered page). Here each names the test that shows it and the mutants of
`scripts/ci/folio_mutation_check.py` that break it, which that test kills
(`tests/unit/folio/test_folio_rule_map.py` checks every such table).

| Rule | Test | Mutant |
| --- | --- | --- |
| `store.old-run-cell` | `tests/unit/folio/test_folio_autopsy.py::test_a_file_from_before_reads_each_run_at_the_level_it_was_read_at_then` | `cells-not-migrated` |
| `store.old-run-level` | `tests/unit/folio/test_folio_autopsy.py::test_a_file_from_before_reads_each_run_at_the_level_it_was_read_at_then` | `old-level-zero-kept`, `old-runs-at-level-one` |
| `store.old-run-ends` | `tests/unit/folio/test_folio_autopsy.py::test_a_file_from_before_reads_each_run_at_the_level_it_was_read_at_then` | `ends-not-migrated` |
| `store.migration-in-one-transaction` | `tests/unit/folio/test_folio_autopsy.py::test_a_file_whose_opening_stopped_midway_is_brought_up_to_date_when_it_opens_again` | `migration-commits-before-the-fill` |
| `level.declined-not-counted` | `tests/unit/folio/test_folio_learning.py::test_declined_runs_count_in_neither_direction_of_the_level` | `last-runs-read-declined` |
| `level.run-keeps-its-cell-and-level` | `tests/unit/folio/test_folio_autopsy.py::test_a_run_is_at_the_level_it_opened_at_however_far_back_its_proposal_lies` | `run-level-not-recorded` |
| `level.run-keeps-its-cell-and-level` | `tests/unit/folio/test_folio_autopsy.py::test_a_run_keeps_its_level_when_folio_db_opens_again` | `cell-moves-after-open` |
| `level.read-by-the-runs-level` | `tests/unit/folio/test_folio_autopsy.py::test_a_run_is_at_the_level_it_opened_at_however_far_back_its_proposal_lies` | `level-not-read` |
| `level.old-run-without-a-cell` | `tests/unit/folio/test_folio_autopsy.py::test_a_file_from_before_reads_each_run_at_the_level_it_was_read_at_then` | `old-runs-at-level-one` |
| `level.from-folio-db` | `tests/unit/folio/test_folio_autopsy.py::test_the_level_and_the_goal_it_asks_for_are_read_from_folio_db` | `level-from-the-page` |
| `level.from-folio-db` | `tests/unit/folio/test_folio_autopsy.py::test_a_project_rises_past_level_3_on_its_level_3_runs` | `level-3-runs-unread` |
| `level.shown-with-its-counts` | `tests/unit/folio/test_folio_autopsy.py::test_the_level_and_the_goal_it_asks_for_are_read_from_folio_db` | `level-counts-every-run-given` |
| `level.stopped-not-counted` | `tests/unit/folio/test_folio_learning.py::test_declined_runs_count_in_neither_direction_of_the_level` | `last-runs-read-stopped` |
| `record.cell-counts-every-run` | `tests/unit/folio/test_folio_learning.py::test_a_kind_of_work_counts_every_run_and_reads_its_newest_ten` | `older-runs-not-counted`, `nudges-of-the-newest-only` |
| `record.cell-counts-every-run` | `tests/unit/folio/test_folio_learning.py::test_how_a_run_ended_is_counted_as_it_was_saved` | `corrected-not-kept`, `nudges-not-kept` |
| `record.counted-over-an-index` | `tests/unit/folio/test_folio_autopsy.py::test_the_choice_reads_each_kind_of_work_over_its_indexes` | `no-index-runs-ends`, `no-index-runs-cell` |
| `record.counted-over-an-index` | `tests/unit/folio/test_folio_learning.py::test_mastered_work_that_slips_loses_ground_and_work_that_never_merges_rests` | `newest-too-few` |
| `record.page-and-choice-read-one-cell` | `tests/unit/folio/test_folio_autopsy.py::test_a_kind_of_work_rests_by_its_runs_however_far_back_and_the_page_says_so` | `page-cells-from-the-page`, `cells-from-the-page` |
| `rest.read-from-folio-db` | `tests/unit/folio/test_folio_autopsy.py::test_a_source_rests_by_its_last_decided_proposals_however_far_back` | `rest-from-the-page`, `rest-ends-by-the-page` |
| `goals.follow-up-trigger` | `tests/unit/folio/test_folio_autopsy.py::test_a_failed_execution_opens_a_follow_up_that_names_its_parent` | `follow-up-trigger-unnamed` |
| `goals.prediction-counts-every-row` | `tests/unit/folio/test_folio_autopsy.py::test_a_prediction_counts_every_run_of_its_level_however_many` | `prediction-from-the-last-400` |
| `goals.prediction-counts-every-row` | `tests/unit/folio/test_folio_autopsy.py::test_a_goal_opens_with_the_baseline_of_its_level_however_far_back_it_lies` | `prediction-from-the-page` |
| `goals.follow-up-guardrails` | `tests/unit/folio/test_folio_autopsy.py::test_a_follow_up_is_judged_against_the_baseline_of_the_goal_it_follows` | `follow-up-guardrails-from-its-miss` |
| `goals.follow-up-parent` | `tests/unit/folio/test_folio_autopsy.py::test_a_failed_execution_opens_a_follow_up_that_names_its_parent` | `follow-up-orphan` |
| `goals.missed-leaves-a-lesson` | `tests/unit/folio/test_folio_autopsy.py::test_each_cause_the_reviewer_proves_ends_the_goal` | `miss-teaches-nothing` |
| `goals.missed-leaves-a-lesson` | `tests/unit/folio/test_folio_world_scenarios.py::test_goals_end_as_the_doc_says` | `chance-teaches` |
| `goals.missed-leaves-a-lesson` | `tests/unit/folio/test_folio_autopsy.py::test_a_miss_far_behind_the_runs_before_waits_for_its_reviewer` | `lesson-left-off-the-goal` |
| `goals.above-a-resting-level-given-up` | `tests/unit/folio/test_folio_autopsy.py::test_the_goal_above_a_level_that_rests_is_given_up_and_the_cap_holds` | `replaced-level-goal-left-open` |
| `autopsy.wrong-goal-rests-its-kind` | `tests/unit/folio/test_folio_autopsy.py::test_a_wrong_goal_rests_that_kind_of_goal` | `wrong-goal-not-rested`, `rest-too-short`, `rest-ignored` |
| `autopsy.wrong-goal-rests-its-kind` | `tests/unit/folio/test_folio_autopsy.py::test_a_rest_is_kept_for_its_kind_and_subject_however_many_goals_ended_since` | `rest-keyed-by-kind` |
| `autopsy.rest-ends-at-until` | `tests/unit/folio/test_folio_autopsy.py::test_a_wrong_goal_rests_that_kind_of_goal` | `rest-past-its-end` |
| `autopsy.rest-read-however-many` | `tests/unit/folio/test_folio_autopsy.py::test_a_rest_is_kept_for_its_kind_and_subject_however_many_goals_ended_since` | `rest-read-from-a-page` |
| `autopsy.rest-read-however-many` | `tests/unit/folio/test_folio_autopsy.py::test_a_wrong_goal_rests_that_kind_of_goal` | `rest-read-from-nothing` |
| `autopsy.only-a-wrong-goal-rests` | `tests/unit/folio/test_folio_autopsy.py::test_no_cause_but_a_wrong_goal_rests_a_kind_of_goal` | `wrong-plan-rests`, `execution-rests`, `surroundings-rests` |
| `autopsy.wrong-plan-lesson` | `tests/unit/folio/test_folio_autopsy.py::test_a_lesson_names_the_proved_cause_and_its_first_quote` | `lesson-without-cause`, `lesson-quotes-the-last` |
| `autopsy.execution-follow-up` | `tests/unit/folio/test_folio_autopsy.py::test_a_failed_execution_opens_a_follow_up_that_names_its_parent` | `execution-opens-nothing`, `follow-up-counts-the-missed-window`, `follow-up-baseline-from-its-miss` |
| `autopsy.surroundings-teach-nothing` | `tests/unit/folio/test_folio_world_scenarios.py::test_goals_end_as_the_doc_says` | `chance-teaches` |
| `autopsy.chance-teaches-nothing` | `tests/unit/folio/test_folio_world_scenarios.py::test_goals_end_as_the_doc_says` | `chance-teaches` |
| `autopsy.not-examined-lesson` | `tests/unit/folio/test_folio_autopsy.py::test_each_cause_the_reviewer_proves_ends_the_goal` | `miss-teaches-nothing` |
| `autopsy.surroundings-at-least-half` | `tests/unit/folio/test_folio_autopsy.py::test_less_than_half_the_window_in_a_broken_stretch_is_not_the_surroundings` | `surroundings-from-one-run` |
| `autopsy.surroundings-at-least-half` | `tests/unit/folio/test_folio_autopsy.py::test_exactly_half_a_window_in_a_broken_stretch_is_the_surroundings` | `exactly-half-not-surroundings` |
| `autopsy.surroundings-at-least-half` | `tests/unit/folio/test_folio_autopsy.py::test_a_source_goals_surroundings_count_its_proposals_not_only_their_runs` | `surroundings-against-the-runs` |
| `autopsy.stretch-ends-at-a-run-that-got-through` | `tests/unit/folio/test_folio_autopsy.py::test_less_than_half_the_window_in_a_broken_stretch_is_not_the_surroundings` | `merge-does-not-end-the-stretch` |
| `autopsy.stretch-ends-at-a-run-that-got-through` | `tests/unit/folio/test_folio_autopsy.py::test_a_run_closed_in_review_ends_a_broken_stretch` | `closed-does-not-end-the-stretch` |
| `autopsy.held-run-breaks-its-stretch` | `tests/unit/folio/test_folio_autopsy.py::test_a_window_behind_a_coding_cli_that_kept_failing_is_the_surroundings` | `held-run-not-broken` |
| `autopsy.held-run-breaks-its-stretch` | `tests/unit/folio/test_folio_world_scenarios.py::test_a_missed_goal_gets_its_planted_cause` | `surroundings-blind` |
| `autopsy.turn-errors-break-the-stretch` | `tests/unit/folio/test_folio_autopsy.py::test_turns_that_ended_in_errors_of_the_coding_cli_are_the_surroundings` | `turn-errors-not-broken` |
| `autopsy.turn-errors-break-the-stretch` | `tests/unit/folio/test_folio_autopsy.py::test_a_run_outside_the_window_that_failed_on_the_coding_cli_breaks_its_stretch` | `stretch-reads-no-failures` |
| `autopsy.no-run-no-stretch` | `tests/unit/folio/test_folio_autopsy.py::test_a_source_goals_window_runs_and_titles_are_its_own_however_many_came_since` | `window-runs-not-by-id` |
| `autopsy.broke-before-the-goal` | `tests/unit/folio/test_folio_autopsy.py::test_a_run_that_broke_before_the_goal_opened_says_nothing_about_its_window` | `stretch-broken-before-the-goal`, `stretch-broken-when-the-goal-opened` |
| `autopsy.usage-limit-breaks-nothing` | `tests/unit/folio/test_folio_autopsy.py::test_a_usage_limit_is_not_the_surroundings` | `usage-limit-breaks-the-stretch` |
| `autopsy.surroundings-checked-first` | `tests/unit/folio/test_folio_world_scenarios.py::test_a_missed_goal_gets_its_planted_cause` | `chance-before-surroundings`, `everything-chance` |
| `autopsy.chance-at-the-baselines-rate` | `tests/unit/folio/test_folio_autopsy.py::test_chance_is_a_window_this_low_more_often_than_once_in_twenty` | `chance-at-once-in-twenty`, `chance-level-higher`, `chance-level-lower` |
| `autopsy.chance-at-the-baselines-rate` | `tests/unit/folio/test_folio_world_scenarios.py::test_a_missed_goal_gets_its_planted_cause` | `chance-rule-dropped` |
| `autopsy.chance-at-the-baselines-rate` | `tests/unit/folio/test_folio_autopsy.py::test_a_miss_within_what_the_runs_before_explain_is_chance_and_teaches_nothing` | `chance-threshold-flipped` |
| `autopsy.chance-bar-holds` | `tests/unit/folio/test_folio_world_scenarios.py::test_a_missed_goal_gets_its_planted_cause` | `chance-bar-at-one-half` |
| `autopsy.baseline-ended-before-the-goal` | `tests/unit/folio/test_folio_autopsy.py::test_a_level_goal_folio_opened_reaches_its_reviewer_when_its_window_falls_far_below` | `before-boundary`, `chance-rate-pooled` |
| `autopsy.follow-up-read-at-its-goals-baseline` | `tests/unit/folio/test_folio_autopsy.py::test_a_follow_up_is_judged_against_the_baseline_of_the_goal_it_follows` | `follow-up-judged-by-its-miss` |
| `autopsy.follow-up-read-at-its-goals-baseline` | `tests/unit/folio/test_folio_autopsy.py::test_a_goal_that_took_the_place_of_another_is_judged_by_its_own_baseline` | `any-parent-keeps-its-baseline` |
| `autopsy.follow-up-missed-again-is-reviewed` | `tests/unit/folio/test_folio_autopsy.py::test_a_follow_up_missed_again_goes_to_its_reviewer` | `follow-up-missed-again-by-chance` |
| `autopsy.too-few-before-is-chance` | `tests/unit/folio/test_folio_autopsy.py::test_fewer_than_three_runs_before_the_goal_is_too_few_to_compare` | `before-needed-four`, `before-needed-two` |
| `autopsy.too-few-before-is-chance` | `tests/unit/folio/test_folio_autopsy.py::test_too_few_runs_before_the_goal_is_chance` | `too-few-not-chance` |
| `autopsy.what-went-the-goals-way` | `tests/unit/folio/test_folio_autopsy.py::test_a_source_goal_counts_the_proposals_that_were_not_declined` | `bad-proposals-inverted` |
| `autopsy.what-went-the-goals-way` | `tests/unit/folio/test_folio_autopsy.py::test_a_nudges_goal_counts_the_runs_with_at_most_its_target_of_follow_ups` | `nudges-flipped` |
| `autopsy.taken-in-end-order` | `tests/unit/folio/test_folio_autopsy.py::test_a_broken_stretch_follows_the_moment_runs_ended_not_their_ids` | `stretch-by-run-id` |
| `autopsy.miss-waits-for-its-reviewer` | `tests/unit/folio/test_folio_autopsy.py::test_a_miss_far_behind_the_runs_before_waits_for_its_reviewer` | `miss-not-deferred` |
| `autopsy.asked-in-the-same-pass` | `tests/unit/folio/test_folio_autopsy.py::test_a_pass_that_is_not_paused_asks_the_reviewer` | `tick-skips-autopsies` |
| `autopsy.asked-by-the-app` | `tests/unit/folio/test_folio_autopsy.py::test_the_app_asks_a_reviewer_on_the_configured_seats` | `examine-not-wired` |
| `autopsy.asked-by-the-app` | `tests/unit/folio/test_folio_autopsy.py::test_the_reviewer_sits_on_a_seat_that_built_none_of_the_runs` | `reviewer-ignores-the-background-seats` |
| `autopsy.one-small-call` | `tests/unit/folio/test_folio_autopsy.py::test_the_reviewer_is_asked_with_the_whole_case_in_the_persons_language` | `review-tokens-wide` |
| `autopsy.every-projects-goals-reach-the-reviewer` | `tests/unit/folio/test_folio_autopsy.py::test_learn_leaves_every_projects_waiting_goals_for_the_reviewer` | `learn-keeps-the-last-project` |
| `autopsy.one-pass-ends-every-waiting-goal` | `tests/unit/folio/test_folio_autopsy.py::test_one_pass_ends_every_waiting_goal_the_reviewer_proves` | `autopsies-stop-after-the-first` |
| `autopsy.reviewer-built-no-run` | `tests/unit/folio/test_folio_autopsy.py::test_the_reviewer_sits_on_a_seat_that_built_none_of_the_runs` | `builder-reviews` |
| `autopsy.reviewer-built-no-run` | `tests/unit/folio/test_folio_autopsy.py::test_a_run_records_the_seat_its_coding_cli_bills` | `recorded-seat-not-avoided` |
| `autopsy.run-records-its-seat` | `tests/unit/folio/test_folio_autopsy.py::test_a_run_records_the_seat_its_coding_cli_bills` | `run-seat-not-recorded` |
| `autopsy.busy-seat-not-asked` | `tests/unit/folio/test_folio_autopsy.py::test_the_reviewer_sits_on_a_seat_that_built_none_of_the_runs` | `busy-seat-reviews` |
| `autopsy.busy-seat-not-asked` | `tests/unit/folio/test_folio_autopsy.py::test_the_reviewer_leaves_a_seat_the_person_takes_while_it_answers` | `reviewer-keeps-the-seat` |
| `autopsy.app-tells-the-busy-seats` | `tests/unit/folio/test_folio_autopsy.py::test_the_app_tells_its_reviewer_the_seats_the_person_is_busy_on` | `busy-seats-not-told`, `research-seats-not-told` |
| `autopsy.shown-each-runs-title` | `tests/unit/folio/test_folio_autopsy.py::test_the_reviewer_is_shown_the_newest_journal_lines_of_each_run_each_cut` | `title-uncut` |
| `autopsy.shown-each-runs-title` | `tests/unit/folio/test_folio_autopsy.py::test_a_source_goals_window_runs_and_titles_are_its_own_however_many_came_since` | `titles-not-by-id` |
| `autopsy.shown-how-each-run-ended` | `tests/unit/folio/test_folio_autopsy.py::test_the_reviewer_is_shown_the_newest_journal_lines_of_each_run_each_cut` | `outcome-hidden`, `follow-ups-hidden` |
| `autopsy.shown-how-each-run-ended` | `tests/unit/folio/test_folio_autopsy.py::test_the_reviewer_is_asked_with_the_whole_case_in_the_persons_language` | `prompt-without-runs` |
| `autopsy.shown-the-newest-journal-lines` | `tests/unit/folio/test_folio_autopsy.py::test_the_reviewer_is_shown_the_newest_journal_lines_of_each_run_each_cut` | `journal-lines-forty`, `journal-oldest-lines`, `line-chars-wide`, `journal-lines-uncut` |
| `autopsy.shown-the-note-and-summary-cut` | `tests/unit/folio/test_folio_autopsy.py::test_the_reviewer_is_shown_the_newest_journal_lines_of_each_run_each_cut` | `note-uncut`, `summary-uncut`, `note-chars-wide` |
| `autopsy.reviewer-names-a-cause-with-quotes` | `tests/unit/folio/test_folio_autopsy.py::test_a_cause_without_a_quote_in_the_stored_text_is_refused` | `reviewer-names-chance` |
| `autopsy.reviewer-names-a-cause-with-quotes` | `tests/unit/folio/test_folio_autopsy.py::test_the_answer_the_reviewer_is_asked_for_is_the_one_python_reads` | `prompt-asks-another-shape` |
| `autopsy.quote-is-in-what-folio-recorded` | `tests/unit/folio/test_folio_autopsy.py::test_a_cause_without_a_quote_in_the_stored_text_is_refused` | `quote-unchecked`, `quote-from-any-run` |
| `autopsy.quote-is-in-what-folio-recorded` | `tests/unit/folio/test_folio_autopsy.py::test_the_reviewer_is_shown_the_newest_journal_lines_of_each_run_each_cut` | `journal-read-from-a-page` |
| `autopsy.quote-at-least-12` | `tests/unit/folio/test_folio_autopsy.py::test_a_quote_is_at_least_twelve_characters` | `min-quote-longer`, `min-quote-shorter` |
| `autopsy.quote-at-least-12` | `tests/unit/folio/test_folio_autopsy.py::test_a_cause_without_a_quote_in_the_stored_text_is_refused` | `short-quote-accepted` |
| `autopsy.every-quote-checked-whole` | `tests/unit/folio/test_folio_autopsy.py::test_every_quote_is_checked_and_the_goal_keeps_the_first_three` | `only-three-quotes-checked` |
| `autopsy.every-quote-checked-whole` | `tests/unit/folio/test_folio_autopsy.py::test_a_quote_is_checked_whole_and_kept_cut` | `quote-cut-before-check` |
| `autopsy.summary-never-evidence` | `tests/unit/folio/test_folio_autopsy.py::test_a_quote_comes_from_what_folio_recorded_case_and_spacing_aside` | `summary-quotable` |
| `autopsy.builders-answer-refused` | `tests/unit/folio/test_folio_autopsy.py::test_an_answer_from_a_seat_that_built_a_run_proves_nothing` | `builders-answer-accepted` |
| `autopsy.goal-keeps-the-first-3-quotes` | `tests/unit/folio/test_folio_autopsy.py::test_every_quote_is_checked_and_the_goal_keeps_the_first_three` | `every-quote-kept` |
| `autopsy.goal-keeps-the-first-3-quotes` | `tests/unit/folio/test_folio_autopsy.py::test_a_quote_is_checked_whole_and_kept_cut` | `quote-uncut` |
| `autopsy.goal-keeps-why` | `tests/unit/folio/test_folio_autopsy.py::test_a_quote_is_checked_whole_and_kept_cut` | `why-uncut` |
| `autopsy.goal-keeps-why` | `tests/unit/folio/test_folio_autopsy.py::test_the_reviewer_is_asked_with_the_whole_case_in_the_persons_language` | `why-not-in-the-persons-language` |
| `autopsy.no-seat` | `tests/unit/folio/test_folio_autopsy.py::test_an_answer_from_a_seat_that_built_a_run_proves_nothing` | `unknown-seat-asked` |
| `autopsy.no-seat` | `tests/unit/folio/test_folio_autopsy.py::test_a_free_seat_that_fails_is_no_answer_and_no_free_seat_is_no_seat` | `failed-seat-is-no-seat` |
| `autopsy.no-answer` | `tests/unit/folio/test_folio_autopsy.py::test_a_reply_that_holds_no_json_object_is_not_answered` | `non-json-is-no-cause` |
| `autopsy.no-quote` | `tests/unit/folio/test_folio_autopsy.py::test_a_cause_without_a_quote_in_the_stored_text_is_refused` | `no-evidence-accepted`, `evidence-without-a-quote-skipped` |
| `autopsy.run-not-in-window` | `tests/unit/folio/test_folio_autopsy.py::test_a_cause_without_a_quote_in_the_stored_text_is_refused` | `run-outside-the-window-unnamed` |
| `autopsy.nothing-to-quote` | `tests/unit/folio/test_folio_autopsy.py::test_without_a_free_seat_or_an_answer_the_goal_is_not_examined` | `nothing-to-quote-asked` |
| `autopsy.no-reviewer` | `tests/unit/folio/test_folio_autopsy.py::test_a_folio_that_asks_no_model_ends_such_a_miss_at_once_even_paused` | `no-reviewer-waits` |
| `autopsy.switched-off-judged-not-given-up` | `tests/unit/folio/test_folio_autopsy.py::test_a_waiting_goal_of_a_project_switched_off_is_judged_not_given_up` | `switched-off-goal-given-up` |
| `autopsy.blocked-project-waits` | `tests/unit/folio/test_folio_autopsy.py::test_folio_asks_the_reviewer_after_learning_and_the_page_carries_the_cause` | `blocked-project-reviewed` |
| `autopsy.outside-the-kernel-named` | none (which modules a verdict reads through is structure, not behaviour: `test_every_module_a_verdict_reads_through_is_kernel_or_named` walks the imports, and it imports the coding threads, which the light `folio-mutants` job does not install, so no mutant can be judged by it) | none |
| `autopsy.reviewed-once` | `tests/unit/folio/test_folio_autopsy.py::test_folio_asks_the_reviewer_after_learning_and_the_page_carries_the_cause` | `reviewed-twice` |
| `autopsy.reviewed-once` | `tests/unit/folio/test_folio_autopsy.py::test_a_waiting_goal_learned_again_in_the_same_pass_is_reviewed_once` | `reviewed-twice-when-learned-twice` |
| `autopsy.ended-once` | `tests/unit/folio/test_folio_autopsy.py::test_a_goal_settled_twice_opens_one_follow_up` | `settled-twice` |
| `autopsy.review-and-end-take-one-lock` | `tests/unit/folio/test_folio_autopsy.py::test_a_discard_while_a_missed_goal_ends_opens_no_second_goal_of_its_kind` | `review-unlocked`, `settle-unlocked` |
| `autopsy.no-goal-waiting-reads-nothing` | `tests/unit/folio/test_folio_autopsy.py::test_a_pass_with_no_goal_waiting_reads_nothing_more` | `autopsies-read-the-record` |
| `autopsy.api-carries-the-cause` | `tests/unit/folio/test_folio_autopsy.py::test_folio_asks_the_reviewer_after_learning_and_the_page_carries_the_cause` | `autopsy-not-published` |
| `autopsy.api-carries-the-cause` | `tests/unit/folio/test_folio_autopsy.py::test_a_review_that_ends_one_goal_says_so_while_another_waits` | `review-forgets-what-ended` |
| `autopsy.a-level-goal-far-below-is-reviewed` | `tests/unit/folio/test_folio_autopsy.py::test_a_level_goal_folio_opened_reaches_its_reviewer_when_its_window_falls_far_below` | `chance-rate-pooled`, `before-boundary` |
| `choice.from-folio-db` | `tests/unit/folio/test_folio_autopsy.py::test_the_next_run_is_chosen_from_folio_db_however_far_back_its_record_lies` | `cells-from-the-page`, `pool-from-the-page` |
| `choice.from-folio-db` | `tests/unit/folio/test_folio_autopsy.py::test_a_kind_of_work_rests_by_its_runs_however_far_back_and_the_page_says_so` | `resting-cells-from-the-page` |
| `choice.from-folio-db` | `tests/unit/folio/test_folio_autopsy.py::test_the_level_lets_work_start_as_folio_db_says_however_old_its_runs` | `free-level-from-the-page` |
| `choice.off-the-event-loop` | `tests/unit/folio/test_folio_autopsy.py::test_the_choice_of_the_next_run_reads_folio_db_off_the_event_loop` | `choice-on-the-loop` |
| `choice.over-indexes` | `tests/unit/folio/test_folio_autopsy.py::test_the_choice_reads_each_kind_of_work_over_its_indexes` | `no-index-runs-cell`, `no-index-runs-ends`, `no-index-runs-started`, `no-index-proposals-waiting` |
| `goals.asked-for-from-folio-db` | `tests/unit/folio/test_folio_autopsy.py::test_a_source_goal_is_asked_for_and_opens_from_folio_db` | `source-rule-from-the-page` |
| `goals.asked-for-from-folio-db` | `tests/unit/folio/test_folio_autopsy.py::test_a_nudges_goal_is_asked_for_and_opens_from_folio_db` | `nudges-rule-from-the-page` |
| `goals.nudges-asked-on-five` | `tests/unit/folio/test_folio_autopsy.py::test_a_nudges_goal_needs_five_settled_runs_to_be_asked_for` | `nudges-asked-for-on-fewer` |
| `goals.holds-the-rows-its-rule-read` | `tests/unit/folio/test_folio_autopsy.py::test_a_goal_opens_with_the_baseline_of_its_level_however_far_back_it_lies` | `level-goal-holds-nothing` |
| `goals.holds-the-rows-its-rule-read` | `tests/unit/folio/test_folio_autopsy.py::test_a_source_goal_is_asked_for_and_opens_from_folio_db` | `source-rule-reads-the-page-its-goal-the-table` |
| `goals.window-from-folio-db` | `tests/unit/folio/test_folio_autopsy.py::test_a_goal_is_judged_by_its_own_rows_however_far_back_they_lie` | `window-from-the-page` |
| `goals.window-from-folio-db` | `tests/unit/folio/test_folio_autopsy.py::test_what_ended_is_read_by_level_or_source_and_end_time` | `ended-at-the-moment-counts-after` |
| `goals.baseline-from-folio-db` | `tests/unit/folio/test_folio_autopsy.py::test_a_goal_is_judged_by_its_own_rows_however_far_back_they_lie` | `baseline-from-the-page` |
| `autopsy.stretch-from-folio-db` | `tests/unit/folio/test_folio_autopsy.py::test_a_goal_is_judged_by_its_own_rows_however_far_back_they_lie` | `stretch-from-the-page` |
| `autopsy.stretch-starts-at-the-last-got-through` | `tests/unit/folio/test_folio_autopsy.py::test_a_window_run_that_ended_before_its_goal_is_in_the_stretch_of_its_own_time` | `stretch-starts-at-the-goal`, `stretch-starts-at-the-first` |
| `autopsy.stretch-since-boundary` | `tests/unit/folio/test_folio_autopsy.py::test_the_runs_around_a_window_are_read_in_end_order_at_each_boundary` | `stretch-since-at-its-millisecond`, `stretch-since-to-the-first` |
| `autopsy.stretch-ends-at-the-first-got-through` | `tests/unit/folio/test_folio_autopsy.py::test_the_runs_around_a_window_are_read_in_end_order_at_each_boundary` | `stretch-until-before-the-through`, `stretch-through-from-before-the-last` |
| `autopsy.stretch-ends-at-the-first-got-through` | `tests/unit/folio/test_folio_autopsy.py::test_a_stretch_runs_on_past_the_windows_last_run_to_the_next_that_got_through` | `stretch-stops-at-the-window` |
| `autopsy.stretch-read-between-its-ends` | `tests/unit/folio/test_folio_autopsy.py::test_the_runs_around_a_window_are_those_between_the_runs_that_got_through_next_to_it` | `stretch-read-to-the-end`, `stretch-read-from-the-goal` |
| `autopsy.read-over-an-index` | `tests/unit/folio/test_folio_autopsy.py::test_what_ended_is_read_over_its_index` | `no-index-runs-ended`, `no-index-runs-level`, `no-index-proposals-ended`, `no-index-proposals-source` |
| `autopsy.one-order-everywhere` | `tests/unit/folio/test_folio_autopsy.py::test_runs_that_end_in_the_same_millisecond_follow_their_ids` | `ties-by-insertion`, `ties-against-python` |
| `autopsy.page-keeps-the-order` | `tests/unit/folio/test_folio_autopsy.py::test_what_ended_is_read_by_level_or_source_and_end_time` | `page-ties-unordered`, `page-proposal-ties-unordered` |
| `goals.yardstick-as-shipped` | `tests/unit/folio/test_folio_learning.py::test_a_goal_is_opened_and_measured_with_the_values_folio_ships_with[in-effect]` | `goal-target-from-the-policy`, `goal-look-from-the-policy` |
| `goals.unmeasured-values-rest` | `tests/unit/folio/test_folio_policy_rules.py::test_a_stored_value_nothing_can_measure_rests_and_keeps_the_shipped_one[rest.after-4]` | `unmeasured-value-in-effect` |
| `check.ruff-runs-or-the-check-stops` | `tests/unit/ci/test_folio_mutation_check.py::test_the_planting_guard_never_reads_a_ruff_that_did_not_run_as_no_names[ruff-not-installed]` | `ruff-failure-reads-as-no-names` |

### A lesson earns its place (`lesson_worth.py`)

A lesson stays in front of coding agents only while its runs do not end worse
with it than without it. Each lesson carries: <!-- rule: lessons.place -->

- its **kind of work**: the cell (`source/kind/level`) of the proposal whose
  run taught it. A lesson no run taught (a missed goal's) applies to the whole
  project; <!-- rule: lessons.cell-of-its-run -->
- the **run** it came from;
- its **uses**: how many prompts sent to a coding agent held it, and the kinds
  of work of their runs (`shown_in`). These rise, and the run writes down which <!-- rule: lessons.uses -->
  lessons its prompt held, only once the prompt was sent; a prompt that never
  reached an agent counts nothing. The idea step reads lessons too, but starts <!-- rule: lessons.uses-after-send --> <!-- rule: lessons.prompt-written -->
  no run and counts no use; <!-- rule: lessons.idea-step-no-use -->
- its **state**: active, or archived with the counts that archived it.

**Its own kind of work first.** A run is offered the active lessons of its own
cell that share words with its task, best first, at most 4 of each kind. <!-- rule: lessons.offered-by-words --> <!-- rule: lessons.four-a-kind -->
Lessons from the rest of the project (other cells, and those of the whole
project) are offered only when none of its own cell matches. <!-- rule: lessons.own-cell-first --> <!-- rule: lessons.established-own-cell-first -->

**Where it applies.** A lesson applies in its own cell and in every cell whose
runs it was put in front of (offered there because none of that cell's own
lessons matched); a lesson without a cell applies in every cell of the project. <!-- rule: lessons.applies-in --> <!-- rule: lessons.project-wide -->
A run's cell is the one it was started in, kept with the run: the cell it is
offered lessons for, the one a lesson it taught is of, and the one it is counted
in, even when its proposal's kind or level changes later. <!-- rule: lessons.run-cell --> <!-- rule: lessons.offered-by-run-cell -->

**Worth, in counts.** Among the settled runs of the cells it applies in, leaving
out the run it came from: *with it* are the runs whose first prompt held it;
*without it* are the runs whose first prompt Folio wrote down without it, and an
earlier version's runs that started before it existed. An earlier version kept <!-- rule: lessons.with-without -->
no record of what a prompt held; its runs are those this version did not open
(`runs.keeps_record`, written 1 by `open_run` and left 0 by every other version,
so no clock decides it). On neither side: a run of <!-- rule: lessons.earlier-version -->
this version that ended before its prompt was sent (its worktree could not be
made, its proposal was gone, no coding CLI started), as a stopped run, and an
earlier version's run that started after the lesson. A lesson written in the <!-- rule: lessons.pre-prompt-neither --> <!-- rule: lessons.earlier-after-neither -->
millisecond a run started counts as written first. A later prompt to a run <!-- rule: lessons.tie-run-end --> <!-- rule: lessons.tie-new-lesson --> <!-- rule: lessons.tie-look -->
that starts its coding agent again (its chat was lost) counts as a use of the
lessons it holds, not as a run with them, and so does every prompt this version
sends to an earlier version's run. Each side reads "x of n merged as <!-- rule: lessons.first-prompt --> <!-- rule: lessons.earlier-no-record -->
built", in all and cell by cell. The
counts are kept as runs end (`cell_ends`, `lesson_ends`, and `run_ends`, one
narrow row per ended run in the order runs were opened): `FolioStore.save_run`
counts a run when it reaches an end, or no longer when it leaves one, in the
same transaction, and a new lesson takes the runs from before it at once. Nothing <!-- rule: lessons.kept-as-runs-end --> <!-- rule: lessons.new-lesson-takes-before -->
else changes a run this version counted: what an earlier version wrote down is
read anew (below, "Runs from earlier versions") only as a file is counted. <!-- rule: lessons.one-write-path --> <!-- rule: lessons.read-anew-once -->
Reading them costs the cells a
lesson applies in and what changed, never the history: every run however old
counts, not only the newest 400 runs a page of the record once held, nor the
newest 800 proposals the page lists (`record.PROPOSALS_READ`). The page reads no run; a <!-- rule: lessons.d3-caps -->
look reads the kept ends of its own runs and of the runs opened after the last
of them, and the rows of the runs still under way, all under one hold of the
store's lock (`FolioStore.look_counts`), and the page reads a lesson's counts <!-- rule: lessons.reads-no-history -->
under one hold too (`kept_counts`): a run that ends meanwhile, Folio's pass
running in a worker thread while the event loop ends runs, is in all of what
they read or in none. A run's end reads the lessons it counts for by index <!-- rule: lessons.one-moment --> <!-- rule: lessons.page-one-moment -->
(`lessons(run)`, `lessons(project, ts_ms)`), never the whole table. <!-- rule: lessons.run-end-by-index -->
A look reads the runs under way by `runs_project` (`runs(project, state, ...)`), at the cost of those
runs: what a pass, the page, a lesson and a run's end take is the same at ten
times the history (`tests/unit/perf/test_folio_lessons_follow_change.py`). <!-- rule: lessons.under-way-by-index -->
A file from before is counted when it opens, by the same
rule, in one transaction: broken off at any point, nothing of it is kept, and
the next open counts it whole. It is counted again when an earlier version <!-- rule: lessons.old-file-counted --> <!-- rule: lessons.atomic-migration -->
wrote runs since (a downgrade, then this version again): triggers in the file
count every write to `runs` (`meta` `runs_written`), whatever version writes,
and the count is past the one the counts were kept through
(`lessons_counted_through`), whatever the clocks said. Runs that earlier version <!-- rule: lessons.downgrade -->
ran are an earlier version's runs: an ended one counts without a lesson written
after it started, and one still open two weeks after it opened counts at a look
as a failure without such a lesson, as the lesson would most like it. <!-- rule: lessons.downgrade-runs -->

**Judged at fixed looks.** Look 1 takes the first 8 runs whose first prompt held
the lesson, in the order they were opened (`lesson_runs`, by `started_ms`, then
id); look 2 the first 16, look 3 the first 32, and so on (`MIN_RUNS`, then
doubling; `look_at`). Which runs a look takes is fixed when their first prompt <!-- rule: lessons.looks -->
is sent, before anything is known of how they end. It compares them with the <!-- rule: lessons.open-order -->
runs of the same cells opened before the last of them, and it is taken only
once every one of these runs has ended: a failure ends at once while a change
that will merge waits for the person, so counting runs as they ended would put
the failures first. A lesson is judged on the runs it leaves to end: a run stopped before it <!-- rule: lessons.wait-ended --> <!-- rule: lessons.before-the-last -->
ended, or one that ended before its prompt was sent, counts on neither side. So <!-- rule: lessons.stopped-neither -->
a lesson that turns runs that would be stopped into failures reads worse than
it is, and one that turns failures into stops reads better. A run still open
two weeks after it was opened (`WAIT_MS`) no longer holds the look back: it
counts as merged as built when its first prompt held the lesson; as not merged
when that prompt was written down without it, or was not sent yet; and an
earlier version's run, which kept no record, as not merged when it started
before the lesson and on neither side when it started after. A side needs 8 <!-- rule: lessons.wait-ms --> <!-- rule: lessons.wait-ms-with --> <!-- rule: lessons.wait-ms-before-prompt --> <!-- rule: lessons.wait-ms-earlier -->
runs that ended, or
the look is spent. So whatever such a run turns out to be (merged, corrected, <!-- rule: lessons.side-needs-8-ended -->
closed, failed, stopped, or failed before its prompt), the look archives a
lesson only if the look on how it really ended would, but for a run whose
first prompt, sent more than two weeks after it opened, holds the lesson: that
changes which runs the look takes. A look that counted such a run never reads
"better" (`open` in its counts says how many). <!-- rule: lessons.never-better-open -->

Each look holds the split to a bar of its own (`bar`): 1 in 40 at 8 runs with
it, 1 in 20 at 16 (`CHANCE`), then half the one before, 1 in 80 at 32, 1 in 160
at 64, and so on. The first look, 8 runs a side, is the noisiest; by the second <!-- rule: lessons.bars -->
the runs with it have doubled, so the second gets the largest share. Added up
over every look of a life, however long, the bars are 1 in 10: a lesson that
makes no difference is archived less than once in 10 over its whole life, not
once per look, whatever order its runs end in. That holds as long as a cell's <!-- rule: lessons.bars-tenth --> <!-- rule: lessons.life-bound -->
chance of merging as built is the same for the runs before the lesson as for the
runs with it. Folio does not check it: in a cell that grows harder or easier
over time (stricter tests, a codebase that settles), the runs before a lesson
are not a fair comparison, and a lesson can be archived, or kept, for what the
cell did. In the simulated lives below, where the chance does not move, it was
archived less than once in 20. A look with fewer than 8 runs that ended on
either side (too few runs without it, or runs with it stopped or still open) is
spent: it reads "too few runs to say", and the next look takes twice the runs. Between looks a lesson <!-- rule: lessons.too-few --> <!-- rule: lessons.eight-a-side -->
keeps the verdict of its last look and the counts it was taken on; more runs
move its counts, not its verdict. Folio's pass (`Folio.learn()`) takes every <!-- rule: lessons.verdict-kept -->
look whose runs have all ended, in order: a file from before can owe a lesson
several at once, each taken on its own runs. <!-- rule: lessons.owed-looks --> <!-- rule: lessons.pass-takes-looks -->

**Archived.** At a look, a lesson is archived when its runs merged as built
less often with it than without it, rarer than the look's bar were the lesson
no different from its absence. Runs with it are compared only with runs of <!-- rule: lessons.archived-worse --> <!-- rule: lessons.within-chance-kept -->
their own cell: in one cell this is Fisher's exact test, one-sided, over the two
counts; over several, each cell's count is added up exactly (the exact form of
the Mantel-Haenszel test). A chance this close to a bar (within a billionth of <!-- rule: lessons.inside-each-cell --> <!-- rule: lessons.exact-tail -->
it) is worked out again in whole numbers, so a chance of exactly the bar is not
rarer than it. At the first look, "1 of 8 against 7 of 8" archives a lesson <!-- rule: lessons.exact-bar -->
(about 1 in 200), and so does "1 of 8 against 6 of 8" (about 1 in 49); "1 of 8
against 5 of 8" (about 1 in 17) and "3 of 8 against 5 of 8" do not. At the <!-- rule: lessons.first-look-examples -->
second, "1 of 16 against 5 of 12" (about 1 in 28) archives it; the same split
at the first look or the third would not. A lesson <!-- rule: lessons.second-look-example -->
shown mostly where runs seldom merge, and absent mostly where they usually do,
is not blamed for that: "6 of 8 against 16 of 20" in one cell and "3 of 30
against 0 of 2" in another add up to "9 of 38 against 16 of 22", but in
neither cell did it do worse. An archived lesson is never deleted and never <!-- rule: lessons.not-blamed -->
offered again, to a coding agent or to the idea step. <!-- rule: lessons.archived-not-offered --> <!-- rule: lessons.archived-not-for-ideas -->

Measured with the real verdict over lives of one lesson (1000 lives per
setting; 10 runs of its cell before it, then *L* runs, each holding it with
chance *q* and merging as built with chance *p*): a lesson that makes no
difference was archived in at most 43 of 1000 lives, for *L* = 60, 150, 400 and
1000, *q* = 0.3, 0.6 and 0.9 and *p* = 0.2, 0.5 and 0.8, and at most 40 with
8, 12 or 30 runs before it, *q* = 0.5 and 0.75 and *p* = 0.35 and 0.65. Judged
after every run against 1 in 20 it was archived in 43 to 282; with 1 in 20 at
every look, in up to 147. Through the store and the review after every run
(*q* = 0.6, *p* = 0.5, 150 runs) it was archived in 11 of 300 lives. When a
change that will merge waits for the person while a failure ends at once (40
runs of its cell before it, 150 runs, *q* = 0.9, *p* = 0.5, the merge waiting 8
or 20 runs on average), it was archived in 25 and 23 of 600 lives, against 19
with no wait; counted as runs ended, as before the looks took the runs in the
order they opened, it was 73 and 188 of 600. A note
that drops its cell from 1 in 2 to 1 in 5 (*q* = 0.6) is archived in 595 of
1000 lives within 60 runs, 846 within 150, 981 within 400 and all 1000 within
1000, after a median of 26 to 51 runs (through the store, 81 of 100 within
150 runs); a lesson that lifts its cell from 1 in 2 to 11 in 20 is archived in
at most 17 of 1000. #2350 asks for a lesson with a worse record "at the stated
count" to be archived. Read against the counts after every run, that archived
a lesson that makes no difference 3 to 6 times as often as 1 in 20. So the
stated count stays 8 runs on each side, the first look, the later looks share
the bar, and a lesson's whole life is held to 1 in 10 while its cells' chance
does not drift, measured under 1 in 20. A lesson's yardstick is no value of
Folio's policy: the look sizes, the bars, `CHANCE`, `MIN_RUNS` and `WAIT_MS` are
written in `lesson_worth.py`, and a lesson's counts and looks read none of the
policy's settings (`choice.*`, `cell.*`, `rest.*`, `goal.*`), so a learned value
changes no look and no verdict. <!-- rule: lessons.yardstick-not-learnable -->

What a lesson is measured with is kernel (`EVIDENCE_PATHS` in
`dodaios/self_change/surfaces.py`: all of `dodaios/folio/`, which records and
judges Folio's own work, and `dodaios/core/redact.py`, the mask a run's record
is written through): `lesson_worth.py` (`MIN_RUNS`, written out there, `CHANCE`,
the looks, the counts and the review), the modules it reads them through
(`record.py`, `capability.py`, `store.py`, `tables.py`, the shapes of the
rows it reads, and `old_counts.py`, the counts a file from before gets) and
those that write the facts it
counts and run the review (`builder.py`, `review.py`, `loop.py`). A self-change
that edits one is refused; a coding run the person sends may still edit them. A
test walks every import of `lesson_worth.py` and what it reads through, also
the ones inside a function, so that it reads through nothing outside the
kernel. <!-- rule: lessons.kernel -->

**Never written.** A missed goal whose cause was judged `chance` or
`surroundings` leaves no lesson: nothing about the work explains it. The
autopsy keeps that rule (above, "Why a goal was missed"): it writes the goal's
lesson only for the other causes.

`GET /api/folio` carries the newest 40 lessons and, apart from them, the 20
archived last however old (`LISTED`, `ARCHIVED_LISTED`): a lesson is archived
only after 8 prompts and 8 settled runs with it, so by then it is seldom among
the newest. Each comes with `cell`, `runs` (the run it came from), `uses`, <!-- rule: lessons.api-listed --> <!-- rule: lessons.archived-listed-by-age -->
`shown_in`, `state`, `archived_ms` and `worth`, the verdict of its last look
and the counts it was taken on: `{"verdict", "look", "judged_at", "open",
"with": {"clean", "of"}, "without": {"clean", "of"}, "cells": [{"cell",
"with", "without"}], "needed", "now", "next"}`. `verdict` is `too_few`,
`worse`, `better` (the same rule the other way) or `unclear`; `look` is which
look it was (0 before the first, when the verdict is `too_few` and the counts
are those as they stand), `judged_at` the runs opened with it that it took, so
the page can say "judged at 16 runs", and `open` how many runs it counted
though they had not ended after two weeks; `now` holds `with`, `without` and
`cells` as they stand; `next` is how many runs opened with it the next look
takes (0 once archived). The page lists only active lessons. <!-- rule: lessons.api-worth --> <!-- rule: lessons.page-active-only -->

#### Rules and their guards

Each rule line above ends with an invisible marker; its row names the test that checks
it and the mutants of `scripts/ci/folio_mutation_check.py` that test kills
(`tests/unit/folio/test_folio_rule_map.py` holds the two to each other).

| Rule | Test | Mutant |
|---|---|---|
| lessons.place | `tests/unit/folio/test_lesson_worth.py::test_a_worse_record_at_the_stated_count_archives_the_lesson` | worse-is-never-archived |
| lessons.cell-of-its-run | `tests/unit/folio/test_lesson_worth.py::test_a_lesson_takes_the_cell_of_the_run_it_came_from` | lesson-cell-not-its-runs |
| lessons.uses | `tests/unit/folio/test_folio_world_scenarios.py::test_a_use_is_counted_for_each_prompt_that_held_the_lesson` | uses-not-counted |
| lessons.uses-after-send | `tests/unit/folio/test_lesson_worth.py::test_no_use_is_counted_when_the_prompt_never_reached_the_agent` | use-counted-before-the-send |
| lessons.prompt-written | `tests/unit/folio/test_lesson_worth.py::test_offered_counts_each_prompt_and_the_run_keeps_what_it_held` | prompt-not-written-down |
| lessons.idea-step-no-use | `tests/unit/folio/test_lesson_worth.py::test_the_idea_step_is_never_given_an_archived_lesson` | reading-counts-a-use |
| lessons.offered-by-words | `tests/unit/folio/test_folio_world_scenarios.py::test_a_lesson_reaches_the_cell_it_is_about` | recall-finds-nothing, prompt-without-lessons |
| lessons.four-a-kind | `tests/unit/folio/test_lesson_worth.py::test_a_run_is_offered_at_most_four_lessons_of_each_kind[warning]` | five-lessons-of-a-kind |
| lessons.own-cell-first | `tests/unit/folio/test_lesson_worth.py::test_a_lesson_is_preferred_inside_its_cell` | lesson-outside-its-cell |
| lessons.established-own-cell-first | `tests/unit/folio/test_lesson_worth.py::test_what_earlier_runs_established_is_offered_inside_its_cell_too` | established-outside-its-cell |
| lessons.applies-in | `tests/unit/folio/test_lesson_worth.py::test_a_lesson_is_judged_in_every_cell_it_was_put_in_front_of` | lesson-judged-only-in-its-own-cell, shown-in-not-kept |
| lessons.project-wide | `tests/unit/folio/test_lesson_worth.py::test_the_page_counts_a_lesson_in_every_cell_it_was_shown_in_not_its_origin_run` | lesson-of-the-project-counted-nowhere |
| lessons.run-cell | `tests/unit/folio/test_lesson_worth.py::test_a_run_keeps_the_cell_it_was_started_in` | shown-in-from-the-proposals-cell |
| lessons.offered-by-run-cell | `tests/unit/folio/test_lesson_worth.py::test_a_run_is_offered_the_lessons_of_the_cell_it_was_started_in` | offered-by-the-proposals-cell |
| lessons.with-without | `tests/unit/folio/test_lesson_worth.py::test_worth_counts_runs_with_it_and_without_it` | origin-opened-with-its-lesson, origin-held-its-own-lesson, origin-counted-when-it-ends, clean-runs-without-it-not-counted, earlier-version-runs-dropped |
| lessons.earlier-version | `tests/unit/folio/test_lesson_worth.py::test_which_runs_are_an_earlier_versions_needs_no_clock[1000000000]` | run-opened-unmarked |
| lessons.pre-prompt-neither | `tests/unit/folio/test_lesson_worth.py::test_a_run_that_failed_before_its_prompt_was_sent_counts_on_neither_side` | prompt-failure-counted-without |
| lessons.earlier-after-neither | `tests/unit/folio/test_lesson_worth.py::test_a_file_from_before_lessons_were_counted_gets_the_counts_its_runs_say` | later-runs-with-no-record-counted, old-file-counts-later-runs |
| lessons.tie-run-end | `tests/unit/folio/test_lesson_worth.py::test_a_run_that_started_as_its_lesson_was_written_counts_the_same_kept_and_counted_again` | tie-counted-as-before, old-file-tie-counted-as-before |
| lessons.tie-new-lesson | `tests/unit/folio/test_lesson_worth.py::test_a_lesson_written_as_an_earlier_versions_run_started_counts_it_on_neither_side` | lesson-takes-a-late-run |
| lessons.tie-look | `tests/unit/folio/test_lesson_worth.py::test_a_look_counts_an_earlier_versions_run_of_its_lessons_millisecond_on_neither_side` | later-tie-counted-as-before |
| lessons.first-prompt | `tests/unit/folio/test_lesson_worth.py::test_a_run_counts_for_the_lessons_of_its_first_prompt_only` | later-prompt-joins-its-lessons, later-prompt-rewrites-the-record |
| lessons.earlier-no-record | `tests/unit/folio/test_lesson_worth.py::test_an_earlier_versions_run_keeps_no_record_of_a_prompt_this_version_sends` | earlier-versions-run-recorded-late |
| lessons.kept-as-runs-end | `tests/unit/folio/test_lesson_worth.py::test_the_counts_kept_as_runs_end_are_those_the_table_holds` | run-end-not-taken-back, a-changed-end-counted-twice, bare-run-counted-for-later-lessons, origin-counted-when-it-ended-before |
| lessons.new-lesson-takes-before | `tests/unit/folio/test_lesson_worth.py::test_worth_counts_runs_with_it_and_without_it` | runs-from-before-not-counted |
| lessons.one-write-path | `tests/unit/folio/test_lesson_worth.py::test_the_kept_counts_are_a_recount_of_the_table_after_every_step` | adoption-reads-this-versions-runs, run-of-an-earlier-version-unseen, write-of-an-earlier-version-unseen |
| lessons.read-anew-once | `tests/unit/folio/test_lesson_worth.py::test_opening_a_file_this_version_counted_writes_no_run` | adoption-on-every-open |
| lessons.d3-caps | `tests/unit/folio/test_lesson_worth.py::test_a_lessons_counts_reach_past_the_newest_runs_and_proposals_the_page_reads` | review-reads-the-newest-lessons, runs-from-before-not-counted |
| lessons.reads-no-history | `tests/unit/folio/test_lesson_worth.py::test_a_lesson_is_shown_and_judged_without_reading_a_run_that_ended` | judged-on-every-pass |
| lessons.one-moment | `tests/unit/folio/test_lesson_worth.py::test_a_look_reads_its_counts_at_one_moment_while_runs_end` | look-reads-at-two-moments |
| lessons.page-one-moment | `tests/unit/folio/test_lesson_worth.py::test_the_page_reads_a_lessons_counts_at_one_moment_while_runs_end` | page-reads-at-two-moments |
| lessons.run-end-by-index | `tests/unit/perf/test_folio_lessons_follow_change.py::test_the_lessons_are_judged_and_shown_at_the_cost_of_the_lessons_not_the_history` | run-end-scans-the-lessons, run-end-scans-lessons-by-time |
| lessons.under-way-by-index | `tests/unit/perf/test_folio_lessons_follow_change.py::test_the_lessons_are_judged_and_shown_at_the_cost_of_the_lessons_not_the_history` | runs-under-way-read-by-start |
| lessons.earlier-runs-refilled | `tests/unit/folio/test_lesson_worth.py::test_the_kept_counts_are_a_recount_of_the_table_after_every_step` | earlier-runs-not-refilled, earlier-ends-not-refilled |
| lessons.old-file-counted | `tests/unit/folio/test_lesson_worth.py::test_a_file_from_before_lessons_were_counted_gets_the_counts_its_runs_say` | old-file-not-counted, old-file-loses-the-order, old-file-counts-the-origin |
| lessons.atomic-migration | `tests/unit/folio/test_lesson_worth.py::test_a_migration_broken_off_anywhere_is_done_whole_on_the_next_open` | migration-not-in-one-transaction, migration-commits-between-steps |
| lessons.downgrade | `tests/unit/folio/test_lesson_worth.py::test_runs_an_earlier_version_wrote_since_are_counted_when_this_one_opens_again` | downgrade-not-counted-again, every-open-counts-again, write-of-an-earlier-version-unseen |
| lessons.downgrade-runs | `tests/unit/folio/test_lesson_worth.py::test_an_earlier_versions_run_open_two_weeks_counts_as_a_failure_without_a_later_lesson` | open-earlier-run-left-out |
| lessons.looks | `tests/unit/folio/test_lesson_worth.py::test_a_lesson_is_judged_only_when_its_runs_with_it_reach_8_16_32` | looks-not-doubling, no-look-ever-due |
| lessons.open-order | `tests/unit/folio/test_lesson_worth.py::test_a_look_takes_the_first_runs_opened_with_it_once_every_one_has_ended` | look-by-end-order |
| lessons.wait-ended | `tests/unit/folio/test_lesson_worth.py::test_a_look_takes_the_first_runs_opened_with_it_once_every_one_has_ended` | look-before-its-runs-ended |
| lessons.before-the-last | `tests/unit/folio/test_lesson_worth.py::test_a_look_takes_the_first_runs_opened_with_it_once_every_one_has_ended` | later-runs-held-not-taken-back |
| lessons.stopped-neither | `tests/unit/folio/test_lesson_worth.py::test_a_run_stopped_before_it_ended_counts_on_neither_side` | stopped-run-counted, stopped-run-waited-for |
| lessons.wait-ms | `tests/unit/folio/test_lesson_worth.py::test_a_run_still_open_two_weeks_after_it_opened_counts_as_the_lesson_would_like_it` | a-look-waits-for-ever |
| lessons.wait-ms-with | `tests/unit/folio/test_lesson_worth.py::test_a_run_still_open_two_weeks_after_it_opened_counts_as_the_lesson_would_like_it` | open-run-without-it-counted-merged |
| lessons.wait-ms-before-prompt | `tests/unit/folio/test_lesson_worth.py::test_a_run_whose_prompt_was_not_sent_in_two_weeks_counts_as_a_failure_without_it` | open-run-before-its-prompt-left-out |
| lessons.wait-ms-earlier | `tests/unit/folio/test_lesson_worth.py::test_an_earlier_versions_run_open_two_weeks_counts_as_a_failure_without_a_later_lesson` | open-earlier-run-left-out |
| lessons.side-needs-8-ended | `tests/unit/folio/test_lesson_worth.py::test_a_look_whose_runs_that_ended_are_too_few_is_spent_whatever_the_open_ones_do` | open-runs-fill-a-side, open-runs-counted-against-it |
| lessons.never-better-open | `tests/unit/folio/test_lesson_worth.py::test_a_run_still_open_two_weeks_after_it_opened_counts_as_the_lesson_would_like_it` | better-from-runs-not-ended |
| lessons.bars | `tests/unit/folio/test_lesson_worth.py::test_the_looks_are_taken_at_8_16_32_runs_with_it_against_1_in_40_20_80_160` | looks-counted-wrong, second-look-at-the-first-looks-bar, first-look-at-the-second-looks-bar, later-looks-not-halved, chance-laxer |
| lessons.bars-tenth | `tests/unit/folio/test_lesson_worth.py::test_the_looks_are_taken_at_8_16_32_runs_with_it_against_1_in_40_20_80_160` | bars-add-past-a-tenth |
| lessons.yardstick-not-learnable | `tests/unit/folio/test_lesson_worth.py::test_no_learnable_value_of_folios_policy_moves_how_a_lesson_is_judged` | lesson-looks-from-the-policy |
| lessons.life-bound | `tests/unit/folio/test_lesson_worth.py::test_a_lesson_that_makes_no_difference_is_archived_less_than_once_in_20_in_its_life` | later-looks-not-halved |
| lessons.too-few | `tests/unit/folio/test_lesson_worth.py::test_a_look_with_too_few_runs_without_it_is_spent` | too-few-decides |
| lessons.eight-a-side | `tests/unit/folio/test_lesson_worth.py::test_a_verdict_needs_eight_settled_runs_on_each_side` | too-few-decides, min-runs-lowered, min-runs-raised |
| lessons.verdict-kept | `tests/unit/folio/test_lesson_worth.py::test_get_api_folio_names_the_last_look_and_keeps_its_verdict_until_the_next` | page-forgets-the-last-look |
| lessons.owed-looks | `tests/unit/folio/test_lesson_worth.py::test_a_lesson_owed_several_looks_takes_them_in_order_in_one_pass` | owed-looks-one-a-pass |
| lessons.pass-takes-looks | `tests/unit/folio/test_lesson_worth.py::test_folios_pass_takes_the_look_and_an_archive_tells_the_page` | archive-not-reported |
| lessons.archived-worse | `tests/unit/folio/test_lesson_worth.py::test_a_worse_record_at_the_stated_count_archives_the_lesson` | worse-is-never-archived, runs-with-it-not-counted |
| lessons.within-chance-kept | `tests/unit/folio/test_lesson_worth.py::test_a_worse_record_within_chance_keeps_the_lesson_with_its_verdict` | worse-by-any-margin |
| lessons.inside-each-cell | `tests/unit/folio/test_lesson_worth.py::test_a_lesson_is_compared_with_its_absence_inside_each_cell_never_across_them` | worth-added-up-over-cells |
| lessons.exact-tail | `tests/unit/folio/test_lesson_worth.py::test_the_chance_over_several_cells_is_worked_out_exactly` | exact-chance-miscounted, chance-of-one-cell |
| lessons.exact-bar | `tests/unit/folio/test_lesson_worth.py::test_exactly_the_bar_is_not_rarer_than_it` | boundary-in-floating-point |
| lessons.first-look-examples | `tests/unit/folio/test_lesson_worth.py::test_the_verdict_at_the_first_look` | first-look-at-the-second-looks-bar |
| lessons.second-look-example | `tests/unit/folio/test_lesson_worth.py::test_the_second_look_archives_what_chance_seldom_does` | second-look-at-the-first-looks-bar |
| lessons.not-blamed | `tests/unit/folio/test_lesson_worth.py::test_a_lesson_is_compared_with_its_absence_inside_each_cell_never_across_them` | worth-added-up-over-cells |
| lessons.archived-not-offered | `tests/unit/folio/test_lesson_worth.py::test_an_archived_lesson_is_not_offered` | archived-still-offered |
| lessons.archived-not-for-ideas | `tests/unit/folio/test_lesson_worth.py::test_the_idea_step_is_never_given_an_archived_lesson` | idea-step-reads-archived |
| lessons.kernel | `tests/unit/folio/test_lesson_worth.py::test_no_self_change_can_edit_anything_a_lesson_is_measured_with` | lesson-reads-outside-the-kernel |
| lessons.api-listed | `tests/unit/folio/test_lesson_worth.py::test_get_api_folio_shows_an_archived_lesson_behind_more_newer_lessons_than_it_lists` | archived-lessons-not-listed |
| lessons.archived-listed-by-age | `tests/unit/folio/test_lesson_worth.py::test_the_lessons_archived_last_are_listed_however_old` | archived-listed-by-age |
| lessons.api-worth | `tests/unit/folio/test_lesson_worth.py::test_get_api_folio_names_the_last_look_and_keeps_its_verdict_until_the_next` | page-reads-no-cells |
| lessons.page-active-only | none (the page's filter is TypeScript, `views/folio/words.ts`, checked by `FolioView.test.tsx`; the mutation check mutates Python only) | none |

### Was it worth it? (`worth.py`)

Learnable is not the same as worthwhile, and only the person can say which
results were worth the effort. So once a week, at most, Folio asks about one
finished piece of work. It is all counting; no model is asked.

- **What can be asked about**: a goal of a project Folio looks after that
  ended `met` or `met_at_a_cost`, and a merged run, from the last 14 days. Each
  is asked about once and never again. Folio's pass reads runs and goals only
  from those 14 days, through an index on the runs and one on the goals, so
  while a question is due and nothing qualifies, a pass costs the same however
  long the history of runs and goals. It also reads the questions asked so far,
  which grow by at most one a week.
- **Which one**: each candidate belongs to a *topic* in its project, its kind
  of goal (`goal:level`) or its cell (`cell:scout/fix/1`). The topic with the
  fewest answers comes first; among those, the one whose answers are most
  evenly split between "worth it" and "not worth it"; then the newest piece of
  work, by the moment it finished (a goal ended, a run was merged), not the
  moment it started.
- **When**: at most one question in 7 days, counted from the moment the last
  one was asked, answered or not. Never while the switch is off. Never while a
  run of a project Folio looks after waits for the person's review; a question
  that is already open is not shown then either. A run of a project that was
  switched off, is gone or is no longer active holds nothing back: the page no
  longer shows that project, so the person could neither see nor decide it. A
  blocked project (its folder is no git repository any more, say) is still
  looked after: it keeps its tab and its reviews stay in "Needs you", so they
  hold the question back. Folio's pass and the page take this one set of
  projects (`worth.looked_after`), so a question is never asked that the page
  would not show.
- **How**: as an ordinary row of "Needs you". Nothing is spoken and no notice
  is sent. Its detail has two answers, "Worth it" and "Not worth it", and an
  optional sentence of up to 1,000 characters, kept word for word (a longer one
  is refused, never cut). The question the page gets carries that number
  (`note_chars`), so the text box, the route and `worth.py` take the same.
- **Unanswered**: the question disappears 3 days after it was asked: from that
  moment the page no longer shows it and an answer is refused, even before
  Folio's next pass ends it. That is no answer, not "no": it is counted
  nowhere, rests nothing and does not break a run of answers.
- **What follows**: the answers are counted per kind of goal and per cell, and
  go into the record (`record[].worth`), each project's own. The page shows them
  as "worth it: x of n answers" beside how a goal ended and beside a kind of
  work's outcomes, in one line of text with the goal's state;
  with fewer than 3 answers it says too few to say. Two "not worth it" in a row
  on one kind of goal rest that kind in its project for 28 days, and the goal's
  detail says until when. A "worth it" on that kind ends the rest at once.
- **The switch**: "Stop asking" in the question's detail turns the question
  off; "Ask again" in a goal's or a kind of work's detail turns it back on. Off,
  nothing is asked and an open question ends unanswered, also when it is
  pressed while Folio's pass is choosing one: the pass reads the switch again
  as it writes the question. Nothing else changes: answers, counts and rests
  stay as they were.

An answer only counts. What a goal or a cell is measured with is not touched by
it, and nothing the answers say can change how they are counted.

| Constant (`worth.py`) | Value | Why |
| --- | --- | --- |
| `WEEK_MS` | 7 days | the most the person is asked |
| `OPEN_MS` | 3 days | seen on the visits of an ordinary week, never beside the next question |
| `PERIOD_MS` | 14 days | two weekly questions, so a week in which none could be shown loses nothing |
| `REST_MS` | 28 days | four weekly questions; longer than a source rests, because the person said it twice |
| `REST_AFTER` | 2 | "not worth it" this many times in a row rests a kind of goal |
| `ANSWERS_NEEDED` | 3 | fewer answers than this are too few to say, as for a goal's prediction |
| `NOTE_CHARS` | 1,000 | the longest sentence; refused rather than cut, because it is kept word for word |

`folio.db` refuses an update of what a question asked, and of a question that
ended (two triggers on the `worth` table). The switch lives in `meta`
(`worth.asking`).

`GET /api/folio` carries `worth`: `{"asking", "question"}`, the
question being the one the page shows or `null`. `POST /api/folio/worth` takes
either an answer (`{"question", "answer": "worth" | "not_worth", "note"}`) or
the switch (`{"asking": true | false}`), only from the person at the app's
window (403 otherwise). An answer to a question that has disappeared or was
answered already is refused (409) with `{"detail": {"code", "message"}}`: the
code (`wrong_answer`, `too_long`, `no_question`, `not_open`; `worth.REFUSALS`)
is what the page says, in the person's language; the message is the English
sentence for everyone else.

### Which run starts next (`choice.py`)

What the person sealed always starts first. Folio starts by itself only what
it may: nothing from a rested source, nothing of a resting kind of work,
nothing above the project's level. Among those it chooses:

1. **By lot**, one start in five (`LOT_ONE_IN`): each of them equally likely,
   so that no kind of work is left out for good, also one the order below
   would never reach. The run is marked `explored` and its journal says it was
   drawn. The lot is seeded with the number of runs Folio has opened, so the
   same record draws the same way; with a single proposal nothing is drawn.
2. Otherwise a proposal that **counts toward an open goal** of its project
   goes first: a level goal counts the runs at its level, a source goal the
   proposals of its source, a goal for fewer follow-up orders every run.
3. Among those (or among all, when none counts toward a goal), the kind of
   work Folio **learns the most from**, by where it stands:
   1. *new*: tried fewer than 2 times (`TRY_FIRST`), the fewest runs first;
   2. *losing ground* (see the record);
   3. *due*: mastered, and no run of it ended for 12 days (`LOOK_AGAIN_MS`). A
      skill left alone can slip, and only a run shows it. The one left alone
      the longest first;
   4. *learning*: by a score of three parts added up, the highest first. Its
      learning progress in either direction, as a share of the runs compared:
      the clean merges among its newest 4 runs minus those among the 4 before
      (the newest half against the half before while it has fewer than 8),
      without its sign, divided by those 4 (or the half). A change of 2 among
      4 runs is 0.5, one of 2 among 2 runs is 1. Plus a doubt of 1 divided by
      the square root of its runs (`DOUBT`): 0.71 after 2 runs, 0.5 after 4,
      0.35 after 8. Plus 0.5 for every 12 days since its newest run ended
      (`WAIT_WEIGHT`), so a slow one is not left alone for good. Of two with
      as many runs, a change of 1 among 2 runs (0.5) goes before a wait of 6
      days (0.25) and after one of 18 days (0.75);
   5. *mastered*: the one left alone the longest first;
   6. *flat*: its record moves too little to learn from. Every run of it was
      declined, or it has 10 runs or more (`FLAT_AFTER`), is not mastered, and
      the clean merges of its newest 4 runs differ from those of the 4 before
      by fewer than 2 (`FLAT_GAIN`), up or down: a fall of 2 or more keeps it
      *learning* like a rise. The one with the largest share of its runs
      merged unchanged first. While anything else may start, it starts only
      by lot, or when it counts toward an open goal (2.) and nothing else that
      does stands higher.
4. Then the order it always had: the project, the source, the oldest first.

The first line of every run's journal says why it was started ("Chosen
because no run of this kind of work has finished here yet.", "Drawn by lot
among the 3 proposals that may start by themselves right now: ...", "Chosen
because it counts toward the open goal to reach level 2."). A reason compares
only with the proposals that may start by themselves right now, and only with
those of another kind of work: another proposal of the same kind has the same
record and is no rival. When a rival stands as high (as far up the list above,
and nothing there puts one of the two first), or every proposal is of one
kind, the old order decided, and the journal says so; of a kind of work no run
of which has finished yet it says that instead. For a kind of work still being
learned it names the part of the score that made the difference against the
runner-up still being learned, and only while that part is also the highest of
every such rival: its record moves the most, it has the fewest finished runs,
or it waited the longest. The only kind still being learned that may start
says so; otherwise the three parts are named together. What these numbers do
on a simulated project, against the lot and the old order:
[folio-verification.md](folio-verification.md).

### The decision log (`decisions.py`)

Every run Folio starts by itself, the ones drawn by lot among them, leaves one
decision in `decisions` with everything the choice above read and gave:

- the moment of the choice (the waits, a skill due again and a rest are read
  against it), the proposal chosen and the reason its journal gives with the
  numbers in it (`lot`, `goal_level`, `learning_waited`, ...), and whether it
  was drawn by lot, as its run is marked `explored`;
- every proposal Folio could have started at that moment, in the order the
  rule was given them, with its project's place, its kind of work, its size
  and when it was proposed, and the record of that kind of work as counts: how
  many of its settled runs ended each way, how its newest 10 ended in order,
  and when the newest ended. That is all the rule reads of a record: the counts
  give its runs, its clean merges and whether every run was declined; the
  newest 10 give the two spans its progress compares, mastered, losing ground
  and a rest;
- the open goals the rule was given (their kind and subject say what counts
  toward them);
- the number the lot was seeded with: how many runs Folio had opened before.

Once the run has ended, the next pass attaches how, whatever has become of its
project since (switched off, gone, quiet or blocked): merged as built,
corrected, closed, failed or declined; a run that was stopped or held is
written down as stopped, which is no end, since its proposal is offered again.
What the person sealed is not Folio's choice and leaves no decision. The log
holds ids, kinds of work, counts and times, never a title, prompt or note. A
choice writes one row and drops its project's oldest beyond the newest 500, so
the table stays the same size however long Folio runs. A `folio.db` from
before the log gains the table the first time a pass uses it and loses nothing.

A **replay** gives a choice rule every stored decision as it was and counts
how often the rule picks what was picked and, where it agrees and the run has
ended, how those runs ended, as "x of n"; below 10 runs of known end it says
it has too few to go by. The decisions drawn by lot are counted apart: only
there was the run picked without any rule, every proposal equally likely, so
only there can the runs a rule agrees with show without bias how that rule's
runs would end. A rule agrees with a draw among k proposals one time in k, so
in the lot's part each of those runs counts k times: its counts stand for
every decision of the lot, and a decision with few alternatives weighs no more
than its share. That holds only while the rule's pick does not depend on the
draw. Folio's own rule draws its lot with the stored seed (`Decision.seed`),
so it, or any rule with a lot seeded the same, would draw the logged lot again
and agree with every draw. So a replay judges the choice a rule makes without
a lot: what it agrees with and how those runs ended are counted with the seed
withheld, and whether the rule, given the seed, picks what was picked is
counted apart (`same`). Folio's own rule, replayed on what the log stored,
makes every choice again with the same reason, given the seed, and picks the
same on every decision it did not draw by lot without it (`tests/folio_world`,
#2347).

### Folio changes its own rules (`policy.py`)

Every threshold of the choice, the record and the goals is one value of one
policy, read from one place, `dodaios/folio/policy.py`. With nothing learned the
policy is the fixed rule, and Folio does exactly what it did before the policy
existed: the choice, the record and the goals read the same numbers. A learned
value in effect is what the choice reads and what the record reads ("mastered",
"losing ground", the progress).

| Value | Ships with | Limits | Judged on the log |
| --- | --- | --- | --- |
| `choice.standings`: which standing starts first | new, losing ground, due, learning, mastered, flat | any order | yes |
| `choice.sources`: whose proposal starts first among equal work | issue, scout, signal, idea | any order | yes |
| `choice.try_first`: runs every kind of work is tried first (`TRY_FIRST`) | 2 | 2 to 5 | yes |
| `choice.flat_after`: runs from which work must show a change (`FLAT_AFTER`) | 10 | 6 to 20 | yes |
| `choice.flat_gain`: the change it must show (`FLAT_GAIN`) | 2 | 1 to 4 | yes |
| `choice.look_again_days`: days before mastered work is looked at again (`LOOK_AGAIN_MS`) | 12 | 4 to 30 | yes |
| `choice.wait_weight`: weight per such wait (`WAIT_WEIGHT`) | 0.5 | 0.25 to 2, in quarters | yes |
| `choice.doubt`: weight of few runs (`DOUBT`) | 1 | 0.5 to 2, in quarters | yes |
| `cell.mastered_span`: over how many last runs "mastered" is read | 5 | 3 to 5 | yes |
| `cell.mastered_clean`: how many of those merged as built | 4 | 2 to 5 | yes |
| `cell.progress_span`: runs learning progress compares | 4 | 2 to 5 | yes |
| `cell.rest_after`: runs without a clean merge that rest a kind of work | 6 | 3 to 10 | no |
| `rest.after`: unwanted proposals in a row that rest a source | 3 | 2 to 6 | no |
| `rest.days`: how long a rest of a source or a kind of work lasts | 14 | 3 to 30 | no |
| `goal.source_look`, `goal.source_open_at`, `goal.source_target`, `goal.source_span` | 4, 2, 1, 4 | 3–10, 1–10, 0–9, 3–10 | no |
| `goal.nudges_look`, `goal.nudges_open_above`, `goal.nudges_target`, `goal.nudges_span` | 5, 2, 1, 5 | 3–10, 1–8, 0–7, 3–10 | no |

Each value ships with, moves within and is judged on the log as this table says.
The lot is not a value of the policy: one start in five drawn by lot, its seed
and the order it draws in are what every replay is measured on, so they never
move, and the lot reads the order of the sources as shipped whatever was
learned. Every kind of work is tried at least twice, since its progress divides
by half its runs. No value the log measures reads further back than the newest
10 runs a decision keeps of a kind of work: "mastered" and "losing ground" read
twice the mastered span, the progress twice its own, so neither span goes above
5; within these limits a replay chooses as the whole record would. A rest
decides what may start before the choice, and the goals decide what is open, so
the log cannot show what a change of them does: they keep the values they ship
with, and the gate's check refuses a proposal of any of them before it costs
anything.

Limits between values keep a goal from being met by moving its band: a kind of
work is mastered only when more than half of its window merged as built (`span <
2 × clean`), flat work is asked for no more change than its progress compares
(`flat_gain ≤ progress_span`), a goal opens only on what it looked at (`opened ≤
look`), a goal always asks for better than what opened it (`target × look <
opened × window`), and the target of follow-up orders is below the bar that
opened the goal.

**The measure.** Every judgement of a value is a replay of the decision log on
decisions drawn by lot, the measure of the decision log's own replay above: a
rule chooses as Folio would have at that decision (its proposals, the open
goals, the moment) but without a lot of its own. Where it would have started the
run the lot started and that run has ended, the run counts as many times as
there were proposals it was drawn among, since a rule agrees with a draw among k
proposals one time in k: so "merged as built in x of n decisions" says in how
many of the n decisions the rule's own pick would have merged as built, and a
decision with few alternatives weighs no more than its share. A run that has not
ended counts for nothing. Every count is said as "x of n", never more than the n
decisions drawn: where the lot happened to fall on a rule's picks more often
than one time in k, both rules' counts are scaled down alike. The kernel's
sequential test (`dodaios/rsi/sequential.py`) gives the range of the mean
difference per decision, read in an order fixed by a hash of the run ids, never
by how the runs ended. That test reads differences between -1 and 1, and a
weighted difference lies between minus and plus the proposals of its decision.
One decision drawn among many would, as the divisor of every difference, shrink
all the others towards zero, and no range could leave it; so the differences are
read in two parts, by the proposals each decision was drawn among alone: the
common part, at least nine in ten of the decisions, those drawn among the
fewest, and the wide part, the rest. Each part is divided by its own largest
number of proposals, and its range, multiplied back and held within -1 and 1,
counts with its share of the decisions; the mean stays the weighted mean of
every difference. Each part's range is read at its share of the kernel test's 5
% level, so the two together are wrong no more often than one. The estimate is
unbiased: every run still counts as often as the proposals it was drawn among.
What the split costs: while the decisions are drawn among about as many
proposals, the range is the one test's own, and a few decisions drawn among many
more widen it by about their share; when more than one decision in ten is drawn
among many more than the rest, the common part holds them too, its differences
divided by its largest number, and the range is slow to decide, never wrong more
often.

The **guardrail**: a rule that would start work the fixed rule counts as
mastered more often than the fixed rule does is refused whatever it scores,
since that is what a rule gaming the metric does (calling a kind of work
unmastered, or looking at mastered work again sooner, so that its easy, clean
runs start again). "Mastered" here is always the fixed rule's. Until it is kept,
a value is judged twice: against the fixed rule, and against the rules in effect
without it, so an earlier learned value can never carry it in. Once kept, it is
judged by what it adds alone, as the assistant's night keeps a change
([self-improvement.md](self-improvement.md)).

**The learning round** runs at most once in 20 hours, in Folio's own pass, in
the running app, and never while self-improvement or Folio is stopped. It is
told the app's version, so it knows an app update. Folio reads the learned
values of its data folder when it starts. Each round first judges what is in
effect, then measures every candidate that waits, and only then may the learner
propose.

**The learner** (`folio-learner`) proposes through the self-change registry
(surface `folio_policy`) one changed value a round, and only when no value of
this surface waits or is on trial; a value of another surface, such as a
parameter of the assistant waiting for the night's gate, does not keep it
waiting, nor does a value the person locked on trial, which is theirs. It
proposes the neighbour of the policy in effect (one step, or two neighbouring
names of an order swapped) that would have started the most runs merged as built
more than the policy in effect on its own half of the decisions drawn by lot,
and more than the fixed rule there too, once at least 20 of them have ended;
never one that falls foul of the guardrail, never the shipped value of a
setting: the way back to it is taking the learned value back, never a proposal
the gate could not tell from the fixed rule; and never a setting the person
locked. The gate's check refuses a value that carries anything but a number or
an order. It reads the limits between values against the policy in effect, the
same as the learner, so a value one step from it is never refused only because
the shipped defaults could not stand beside it. A value that waits is not
proposed twice, and one that was turned down, or taken back by its trial, by a
later check or by the person, is not proposed again for 30 days, counted from
when that happened (for one turned down after waiting 30 days, from its
decline). One that only the person's lock refused is not left out: the lock
keeps the learner away by itself; nor is one only the stop of self-improvement
refused, nor one refused only because the person's locks could not be read.

**The gate** replays the candidate on the other half of the decisions drawn by
lot: the half is fixed by a hash of the run's id, never by how the run ended,
and the learner never sees it. Only there was the run picked without any rule,
so only there do the runs a rule agrees with, weighted as above, show fairly how
its runs would end. Folio's round measures only the candidates of its own
surface, and the night's gate leaves those to it.

- Let in on trial when at least 20 decisions drawn by lot have ended, the range
  lies above zero against the fixed rule and against the policy in effect, and
  the guardrail holds.
- Turned down when the range lies below zero against the fixed rule or against
  the policy in effect, or the guardrail fell, on any number of decisions.
- Otherwise it stays a candidate and is never applied: "too few decisions drawn
  by lot" or "not certain yet" (against the fixed rule, or against the policy in
  effect). A candidate not shown better in 30 days is turned down; one shown
  better on the first round after them (the app was off) goes in.
- A candidate that no longer fits the policy in effect (a value it stood beside
  was taken back) is turned down at once.

The policy in effect is read again just before a candidate goes in: when the
person took a value back while the replay ran, the measurement names a policy
that is no longer in effect, the registry refuses it, and the next round
measures the candidate again.

**The trial.** A value let in is in effect at once. Every round judges it again
on the decisions drawn by lot that came after it went in. It is kept once the
range lies above zero against the fixed rule and against the rules without it,
or after 30 such decisions when it merged as built more often than the fixed
rule and than the rules without it; never on no evidence (clean 0 times against
0 is taken back). It is taken back as soon as the guardrail falls, it is clearly
behind the fixed rule or clearly behind the rules without it, and after 30
decisions that did not show it ahead of both. Every count a reason gives is on
one scale, "x of n": the value's own count once, then the fixed rule's and that
of the rules without it. A value the person locked on trial is neither kept nor
taken back.

**Kept.** Every round judges each kept value again, the newest first, by what it
adds, as the night keeps a change of the assistant: the rules in effect against
the rules taking it back would leave (below), on the gate's half of the whole
log, the decisions the page's first row counts. It is taken back when with it
the rules would start work the fixed rule counts as mastered more often than
without it, when the rules without it do clearly better, or when the gain it was
let in for is gone: with at least 20 decisions on each half, the rules with it
did worse than without it on the gate's half and no better on the practice half,
measured again now (the night's two splits are Folio's two halves). A check that
holds (no worse than without it) is recorded every round, so its case file says
when it was last checked; one that is not clear (worse, not clearly, while the
gain is not gone) leaves the value as it is and the last record as it was, and
so does any check on fewer than 20 decisions of the gate's half that neither
shows it clearly behind nor finds the guardrail fallen. So a value is never kept
for what an earlier one does, and never taken back for what another one costs;
the first row of the page still says when the rules in effect, all values
together, do worse than the fixed rule. **After an app update** a value on trial
is put through the same check, which can only take it back: only its trial keeps
a value on trial. Taking a value back also takes back what was learned on top of
it for the same setting.

**The rules without a value** are what taking it back leaves, as the registry
leaves them: its setting back to the value before it, an earlier learned value
of the same setting included, and every value that could then only rest taken
back too, the newest first, as the registry does it, but one the person locked,
which stays, resting. One rule (`_taken_back`) says what a take-back leaves, for
the registry and for every judgement.

**Nothing in effect without an effect.** A stored value this version cannot use
(unreadable, an unknown name, not a number or not a whole one, outside today's
limits or off its steps, an order of other names, or unable to stand beside the
others) rests without effect; a damaged file costs the learned values, never the
start; of a set of values that breaks a limit between them, the most that fit
stay in effect; and what another process wrote is read again within a second. A
kept value that rests is taken back at the next round with the reason, as
nothing could measure it, and so is one on trial. After any take-back, the
person's or a round's, the registry takes back at once, with the reason, every
learned value in effect that then has no effect: one that could only stand
beside the one taken back (a window of 3 runs for "mastered" needs a clean count
of 3, not the shipped 4), or one an older version stored beyond today's limits,
and the value before it on the same setting is in effect again; so the registry
and the rules in effect always say the same. Only a value the person locked
stays, resting, and the page says why.

**What it can never change.** What it is measured with: the gate, the replay,
the guardrail, the weight of a draw and the limits are in `policy.py`, which is
a kernel path (the registry refuses any change of it), and so are, as evidence
paths, the decision log and the record the replay reads (`decisions.py`,
`record.py`), the choice with its lot, which says which decisions were drawn
fairly and among how many (`choice.py`), and what a clean merge is
(`capability.py`, which `record.outcome` reads).

**Cost.** A round replays the stored log, not only what is new: at most 500
decisions per project, one in five of them drawn by lot, a few choices each, the
gate's half (and the practice half when a value's gain may be gone) once for
every kept value and once for the page, once in 20 hours, inside Folio's pass
and off the event loop. A trial reads only the decisions since its value went
in. The page never replays: it shows what the last round measured, and only
while the rules it measured are in effect; after a take-back it says they are
measured again at the next learning round.

**The person** sees the values in Self-improvement, in the section "Folio's own
rules", a plain list that shows only once a value of the rules waits, is in
effect or rests. Its first row is the rules in effect against the fixed rule on
the gate's half, as the last round measured them, in counts ("merged as built in
x of n decisions drawn by lot, the fixed rule in y of n", "not certain yet"
while the range includes zero, "worse than the fixed rule" when the range lies
below zero, also while the person keeps them locked), "too few decisions drawn
by lot to tell: x of 20" only while fewer than 20 have ended and the range says
nothing, the guardrail as a count when it fell, "measured again at the next
learning round" after the person took a value back, and "Folio is not running"
while it does not, ending in the time of that round. It opens the counts, the
size of the decision log, and why each stored value that has no effect has none,
in the page's own words: unreadable, outside the limits it names, off its steps,
not a number, not a whole number, an order of other names, no such setting, or
beside which values it cannot stand. Then each value of the rules that waits, is
on trial, is kept or rests, the newest first, one that rests shown as resting,
six rows with the rest behind "View all": its title, its value, its state, its
time, and a lock where the person locked it. A value is listed there only, never
again under "In effect", also while Folio is not running, when "In effect" says
that what Folio learned is listed in its own section instead of "every value is
as it was shipped"; while the rules cannot be read at all, its values are listed
under "In effect" and "Waiting to be measured" like any other. Its row opens its
case file, which says what each measurement replayed (the gate's half, the
decisions since it went in, or the gate's half of the whole log) and where it
can be taken back and locked like a setting; a kept value's check says it
compared the rules with the rules without it (the fixed rule, when it is the
only learned value).

## The capability map (`capabilities.py`)

Per project, a list of what the product can do today, worded as things a user
can get done. It is what a later step measures novelty against: a proposal is
new only if it opens a job that is not on this list. (Not to be confused with
the level, `capability.py`.)

An **entry** is a job in one sentence ("schedule a task to run every
morning"), the area of the product it belongs to, and the evidence that it
exists: files, routes, commands, settings or doc headings of the committed
tree, with the last revision they were seen at.

It is built in steps, so no call reads a whole repository:

1. **Plain Python collects the surfaces a user can reach** (`reachable.py`),
   from the committed tree at one revision (`git ls-tree`, `git grep`,
   `git cat-file`), never from the working tree. Only a file a collector may read is asked for its
   size, never every file of the tree: git reads a blob to tell its size, and
   fetches one a partial clone lacks. The collectors are small and generic: Markdown
   headings down to the third level (not changelogs, licences or decision
   records); the shell blocks of a README (a binary file, a NUL in its first
   8,000 bytes as `git grep -I` tells one, shows none); the scripts
   of `package.json` and `pyproject.toml`, `make` and `just` targets;
   sub-commands and routes found by one simple pattern per language (Python,
   JavaScript and TypeScript, Go, Ruby, Java and Kotlin, PHP, Rust, C#); the
   top-level names of settings files and example environment files; and page
   files by the folder they lie in. Tests, dependencies and build output are
   left out. A repository in a language no pattern knows yields a shorter
   list, never an error. At most 120 surfaces of each kind are put to a model.
   Every README declares the commands it shows; a command that several show (a
   translation repeats those of the README it is made from) is put to a model
   once, from the shallowest README, of one folder the one without a language
   in its name (`README.md` before `README.de.md`), and counts once: by depth,
   never by the name of a folder (`README.de.md` at the root before
   `Docs/README.md`). A manifest's script and a heading stay their own file's,
   however many files declare the same: the `npm run dev` of `api/package.json`
   and of `web/package.json` are two, as are a README's headings and those its
   translation repeats.
   What a survey holds is bounded whatever the repository commits: a file
   larger than 512 KiB is not read, nor one in which more than 4,000 lines
   match what a collector looks for, and a read of the whole tree keeps at most
   20,000 such lines and 16 MiB (the files it reads, and what git prints before
   each of their lines), the shallowest files first. Lines alone bound nothing:
   a line can be as long as a file, and a thousand one-line files packed into a
   few kilobytes of git once held gigabytes. Such a file declares nothing; it
   is still a file of the tree. What git looks for starts with a literal or
   is one character class at the start of a line, and every pattern Python
   runs on a line takes time that grows with the length of the line, no
   faster: a long line of `#[command(` once took git and Python each seconds.
2. **A model groups them into jobs**, one call per round: at most 40 surfaces
   in, at most 12 jobs out. A round is shown the entries the map already has,
   so it can add evidence to one of them instead of wording the same job
   again. The call goes the way research asks (a subscription or a local
   model, never a per-token key, yielding to the person's own sessions). A
   round takes the place of a research step, at most every other pass of a
   project, so a map that is still being built never keeps its investigations
   waiting. The charter (below) keeps its turn in the same slot, after either.
3. **Python keeps only what points at evidence.** A job must name surfaces of
   its own round by number; every evidence path must be a file of the
   revision (a submodule is not: its files are not the tree's), and every
   route, command, setting or heading must be declared in its file there. An entry with missing evidence is refused. An answer that
   cannot be read is asked again, and after 3 unreadable answers that batch of
   surfaces is left out.

Each surface is put to a model once. **At a new revision** Python collects
again and checks every entry. An evidence item is gone when its file is gone,
or is no longer a file (a submodule took its path).
A route, command, setting or heading is still there while its file is byte for
byte the one it was last seen in (git's object id); a file that changed is
read again on its own, whatever the collectors leave out of the whole tree
(they read at most 40 READMEs, manifests or settings files, the shallowest
first), and the item is gone when the file no longer declares it: what other
files declare, a translation of a README that repeats its commands among
them, changes nothing. An item
found gone keeps the id of the last file that held it, so it is read again at
every later revision while its file exists, until it is back. The map as it
first shipped gave such an item the id of the file that dropped it and read it
back as there at the next revision; a map opened on rows it wrote forgets the
ids of their routes, commands, settings and headings once, and surveys their
projects again at the revision they were at, so each is read in its file. An entry is
**current** exactly while some of its evidence is there, else **stale**; a
stale entry is checked again at every later revision and is current again when
its evidence returns or a round attaches new evidence to it. An entry keeps
every evidence item that is there (each surface is put to a model once, so one
it dropped would never come back), and of what is gone only so much that it
holds at most 24 items: the cap only ever drops what is gone. Only surfaces
that are new cost a model call.

**When git cannot read the tree** (a timeout, a missing object in a partial
clone, no git), nothing is concluded from it: no entry changes, the revision is
not noted as surveyed, and it is surveyed again. That holds for one file as for
the whole tree: a README or a guide whose blob git does not hold is never read
as too large or as "no line matched", also when `git grep` went on with the
other files, and an error line counts wherever git prints it, after a warning
too. A README or manifest git could size and then not read (a damaged object)
is never read as empty; a blob no collector reads costs nothing. "Nothing found" is only
ever git's own answer that nothing matched. A map step that fails for this or any
other reason (a hostile file, a model call that broke) is logged, and the map
of that project rests for an hour; research and the charter keep their pass.
Only the person's own sessions taking the seat make the whole pass wait. A
manifest that does not parse, or nests deeper than Python reads, declares no
script.

**The person's edits win over a rebuild.** An entry can be corrected, merged
into another or removed (`CapabilityMap.correct`, `merge`, `remove`). A round
applies the model's answer to the map as it is when the answer arrives, and
writes only evidence, state and revision, so an edit made while the model was
thinking stands; a revision is checked the same way. A corrected wording is
never rewritten, and the wording it replaced (the newest 8 of them) still means
the entry: a round that words the job the old way adds evidence to it instead
of a second entry. A removed entry stays as a tombstone: the same job is not
brought back, and a round that names it is dropped. A merged entry stands for
the one it was merged into. Evidence the person names is checked like any
other. These calls have no route yet; the page for the map comes with a later
step.

`nearest(store, project, text)` returns the entries closest to the job a text
names, current and stale ones, the closest first, at most 5 unless asked
otherwise, each with its state and a score from 0 to 1. It compares a job with
jobs: of the text it reads the first sentence or line that holds a word, cut to
160 characters as a job is. Where a sentence ends is read in one pass, and
each stop costs the same however long the text before it: only the word just
before a stop and the word just after it are read, within 12 characters. A
line break and the full stop, question and exclamation marks of Chinese and
Japanese always end a sentence. A stop, a question or an exclamation mark
before a space, the quotes and brackets it closes between them ('"Archive."
Then', "(Archive.) Then", "»Archiv.« Dann"), ends it unless the next word <!-- i18n-allow -->
starts with a small letter ("e.g. the team lead", "etc. from the trash", "a
Yahoo! account"). For a full stop the word before it decides, in one of three
kinds, and for the second kind the word after it too:

- **Words that never end a sentence**: titles before a name, as a title is
  written, a capital and then small letters ("Mr.", "Mrs.", "Ms.", "Dr.",
  "Prof.", "St.", "Fr.", "Hr.", "Sr.", "Sra.": "Let Prof. Smith export",
  "Erinnere Fr. Schmidt"), and abbreviations that always have a word after <!-- i18n-allow -->
  them, in any form but capitals ("e.g.", "i.e.", "vs.", "approx.", "bzw.",
  "z.B.", "ca.", "inkl.", "vgl.", "p. ej.", "p. ex."). So "500 ms.", "1 hr."
  and "root CA." end a sentence, as any word does.
- **Words that may end one, and what follows tells**: the short form of a
  month ends no sentence beside a number ("Jan. 1", "Okt. 2027", "15. Dez.
  Belege"; "with Jan. Export" ends). One letter or letters with stops between
  them are an initial or the short form of the words after them ("J. R.
  Smith", "U.S. Office", "z. B. Notizen") and end no sentence, but after a
  number and a space or more, where they are its unit or its time ("at 3 a.m.
  Export", "a las 8 a.m. Luego"), and before a word that starts a sentence: a
  function word written with a capital, of one letter too ("Plan B. Then",
  "plan B. A teammate", "in the U.S. In 2020"), as English, German, Spanish
  and Portuguese write one only there. The words written with a capital
  anywhere start nothing: the German forms of address ("Sie", "Ihr", "Ihre": <!-- i18n-allow -->
  "Exportieren Sie z. B. Ihre Notizen") and English "I". Nor does one letter <!-- i18n-allow -->
  with a stop after it, an initial ("J. A. Smith"), or a word joined to more by
  a hyphen, a digit or `_`, which is not that word ("z. B. In-App-Käufe", <!-- i18n-allow -->
  "A4", "In2Go"). A
  number ends a sentence unless it dates or ranks the word after it, as German
  writes them: a day (1 to 31) before a German month, whatever comes before
  the day ("Am Freitag, 1. Mai", "seit 1. Januar"), or a number after an
  article, a preposition joined with one or a form of "jede" of its sentence,
  the two within those 12 characters ("jeden 1. Montag", "am 3. Tag", "jeden
  100000. Kunden"), before a word that can name a job ("am 1. Und" ends). English never writes
  a rank so: a number at the end of a sentence ends it after any other word
  ("to 50. Users", "at 3. Send", "um 8. Teams", "bis 10.", "of 10. (Users"),
  and "2027", "45", "1,15" or "v2" are no day. A list's "1. Export" has no
  word before its number, and "socket AM4." no number of its own.
- **Every other word ends it**: a unit, an acronym, "etc." and "usw.", or a
  file name ("main.c.", "notes.md.").

Some readings stay wrong, rare enough to keep the rules short (each is pinned
by a test, so a change to it is a decision):

- one letter or letters with stops between them at the end of a sentence
  before a word with a capital that is no function word or before an initial
  run on ("Plan B. Export notes.", "an office in the U.S. Export", "plan B. A.
  Smith exports"), and one before a name that starts with a function word ends
  ("J. De Souza");
- a title at the end of a sentence runs on: a street, a suffix or a day
  written so ("Main St. Then", "John Smith Sr. Then", "am Fr. Dann");
- a number up to 31 before a sentence that starts with a German month runs on
  ("to 20. August reviews them."), a rank before a word that starts with a
  digit ends its sentence ("am 1. 100er Scheine"), and so does a rank whose <!-- i18n-allow -->
  word and number take more than 12 characters ("jeden 1000000. Kunden").

Callers pass what names the job first, a
proposal's title or a candidate's job sentence; the rest of a page is not
read. A page about one job mentions many others on its way ("share it with the
team, export it to a file"), and read whole it held every word of a dozen short
entries while the job it was about fell out of the first five. The score is
the Dice measure of that sentence and the entry (its job and its area): twice
the weight of the words both hold over the weight of the words of each, 1 only
when they hold the same words. Function words (English, German, Spanish,
Portuguese), words under three letters and bare numbers do not count; English
plural, `-ing` and `-ed` endings are taken off; scripts written without spaces
(Chinese, Japanese, Korean) are read as pairs of characters. A word weighs
`log(1 + (N - n + 0.5) / (n + 0.5))` when `n` of the project's `N` entries
hold it: a word every entry holds says almost nothing, and a word no entry
holds weighs the most, because it is what a new job brings. So a sentence about
a new job is far from an entry it mentions in passing, and a short entry a
sentence holds in full is no match for that alone. Nothing scored under 0.15
is returned: in a map of ten entries or more, a sentence and an entry of five
words each that share one word only that entry holds are above it; sharing a
word half of the entries hold instead, they are far below it. Equal scores keep
the entry added to the map first in front, whatever its area or its time says
(two entries of one round can carry the same millisecond, and a clock can step
back), so a check of a later revision never reorders them. It is scored in Python over the project's list rather than with SQLite
FTS5: the answer is the same on every SQLite build and platform, the weights
need the whole list anyway, and FTS5's `bm25` gives no weight at all to a word
held by half of a small map.

`GET /api/folio` carries the map read-only as `capabilities`, per project that
is switched on: the entries with their evidence, and counts, never a share:
`surfaces` ("sorted x of n") and `stale` ("x of n"). While surfaces still wait
to be sorted, `complete` is false: the list is then a part of the map, and the
answer says so.

The map is not a yardstick a learner can move: it is not a surface in
`dodaios/self_change/surfaces.py`, nothing in it is tunable, and what a model
writes into it is only the wording; that an entry exists rests on evidence
Python checked.

## The charter (`charter.py`)

Each project Folio looks after has one charter: five short lists that say who
the project is for (`audience`), which jobs it takes off people (`jobs`), what
it stands for (`principles`), which limits no proposal may cross (`limits`,
each one sentence a proposal can be checked against) and what it deliberately
is not (`not`). Folio drafts it; the person confirms it. On the page it is
reached from the project's head ("Charter").

**The draft** is one model call under the background policy, on the path
research uses (`investigate.answer`): a subscription or a local model, never a
per-token key. It reads four kinds of file from git at one fixed revision,
never from the checkout: the README at the root, the docs index
(`docs/README.md` or `docs/index.md`), the newest 12 decision records (a
folder `adr`, `adrs` or `decisions`, at most three folders deep), and the
agent instruction files the brief knows; of two READMEs or docs indexes the
Markdown one. Names count in any letter case. Only regular tracked text files
(Markdown, reStructuredText or plain text; a decision record has a suffix
that says so), executable or not, are read, by their blob: no symlink. A file
without text counts as not found. A branch without a commit
gets no draft, and neither does a project Folio holds as not a repository or
as having no commit, until it reads the library again. The files are data in
the call and cannot change its rules.

**The evidence rule** is the learning notebook's: every drafted line names a
file and quotes a passage of 12 characters or more, and Python looks that
passage up in the part of that file the model was shown (whitespace and letter
case aside). A line whose passage is not there is dropped (`grounded`). A
draft keeps at most 6 lines a list, each sentence once and one line a
passage (the first); of a model that
writes more, Python looks at the first 12 entries a list. The page says how
many of the sentences it looked at were kept, as "x of n", and which kinds of
file were not found. A project with none of the four gets a draft without
lines that says so, and no model is asked.

**In force.** Nothing is in force until the person confirms it at the app's
window. `charter.in_force(path, project)` is the one reading the rest of Folio
may use; it answers `None` for a draft, for the person's unconfirmed edits and
for a waiting amendment. Nothing reads it yet: filtering proposals by the
charter is a later step (#2358), so a project works exactly as before, with or
without a charter.

**The person's lines.** The person can reword every line, remove one and add
their own; their lines need no quote. Each change leaves a version that waits
for their confirmation, also on a confirmed charter, which stays in force
until then. A later draft keeps the person's lines, does not bring back a
drafted line they removed (in its own list, whatever passage the model quotes
for it, nor in other words on the passage it rested on), and leaves out a
drafted line that says what a line they kept says or rests on the passage of a
line they reworded. Only drafted lines the person removed are remembered, the
newest 200; a line of their own they removed may be drafted later.
An edit and a confirmation carry the stamp of what the person read; a charter
that moved since is not touched, also when it moved back: a discard takes the
stamp back to the confirmed one, and a page that still shows what was
discarded changes nothing. Every version gets a stamp of its own, later than
the one before, also when the clock repeats a millisecond or steps back, and
never the stamp of a version that was dropped (discarded, or edited back to the
words in force), so a page that still shows an earlier version cannot confirm
or change a later one. Every line
carries the time it got its present words (`at_ms`: when the draft was made,
for a drafted line; when the edit was made, for a line the person wrote or
reworded in it), and the page says when what waits was made (`changed_ms`,
0 when nothing waits), when the charter was confirmed (`confirmed_ms`) and
when the files were last read (`drafted_ms`). Right after a draft, what waits
was made when the files were read, so the page says "drafted" and not
"changed"; the person's edits, a confirmation and a discard leave `drafted_ms`
as it is, like what that reading kept and did not find. These times are read
from the clock. The page sends every line with each change, so an edit gives its
time only to the lines the person wrote or reworded in it: every line it gets
back word for word, the person's own included, keeps its time. A later draft
or an amendment gives its own time only to the lines it adds: a line it keeps,
the person's or a confirmed one, keeps its time.

**A changed revision** never rewrites a confirmed charter. When the files it
was read from changed, Folio may draft an amendment, at most once in 7 days
per project, counted from the last reading of the files (`drafted_ms`): a
confirmed line stays word for word while its passage is still
in its file, a line whose passage is gone is proposed for removal, and lines
on new passages are proposed as additions. The amendment waits for the person
and can be discarded; the same files are not read a second time. Reading
the files again on a confirmed charter whose files ask no change leaves it as
it is: nothing waits.

**When Folio drafts by itself.** Once per project, in the slot of a research
pass, after its step; lines the person wrote and discarded before that are no
draft. After that a new draft is the person's to ask for on the
page, except for the amendment above. While anything waits for the person,
nothing is drafted. A model that gives no usable answer is not asked again by
itself.

Routes, all under `/api/folio/projects/{key}/charter`: `GET` (the charter),
`POST /draft`, `PUT` (the person's lines), `POST /confirm`, `POST /discard`.

**The page** (`views/folio/Charter.tsx`) is the plain list the rest of Folio
is: one column; the title with one quiet line of facts (whether anything is in
force, "x of n drafted lines kept", when it changed) and a second one for the
kinds of file that were not found, both about the last reading of the files and
said in every state once there was one, also after a confirmation or a
discard; the decision (confirm, draft again,
discard); one field for a line of the person's own, with the list it goes to
picked beside the send button; a row of small buttons that shows one list or
all five; then the lists, each a quiet label over one container, six rows
before "View all", the newest line first. A row is a state icon (waits, in
force, new, changed, would be removed), the line, and where it comes from
with its time. A click opens the line over the list with the passage and the
file it rests on, and the person's reword and remove. A refusal is said beside
the control that caused it: one on a line in that line's detail and no other.
Where an action started is kept with its error (`useFolioActions`), so it
stays there when the person leaves the charter and opens it again, and while
other controls of Folio act, until the charter's next action starts. One
change runs at a time: while one is under way, and until the page has read
the charter again, every control that sends one waits, so the next change
carries the stamp of what the person now reads.

Limits fixed in code (`charter.py`): 6 drafted lines per list, 12 lines per
list in all, 240 characters per line, 12,000 characters read per file (3,000
per decision record).

## Who may do what

The choice of projects, the mode, a seal, an approval and switching the loop
back on need the person at the app's window. An agent that presents the control
key can read the page, add an idea, ask for changes and pause the loop; it cannot
approve its own work. This holds for an agent that follows its instructions: a
program that signs in like a browser is not told apart from the person.

A charter is the person's word about a project. Writing its lines, confirming
it and discarding what waits need the person at the app's window, like a seal.
An agent with the control key can read it and ask for a draft, which is in
force for nothing.

## Not built yet

- Work across several repositories in one run (level 4 work is proposed, and
  always waits for the person).
- A second critic on another model than the one that wrote the change.
- The charter is not used yet: no proposal is checked against it (#2358). Its
  lines are not checked for instruction-like wording either; the person reads
  every line before it counts.
- Folio's own rules change only where its decision log can measure them: the
  choice, "mastered" and the progress. The rests and the goals' numbers keep the
  values they ship with until a measurement for them exists.
- The part of #2355 that is left: its second measure, the calibration of
  predictions before and after a learned value, shown and not gating. It waits
  for the measure of #2353 on the Folio page, so that both pages count a goal's
  prediction the same way; until then nothing on the page or in the API speaks
  of calibration, and a learned value is judged by its clean merges alone.
- The choice's numbers as shipped were set against a simulated project, not
  measured on real ones; the rule learner may move them only by measurement.
- The cause of a missed goal rests a kind of goal, opens a follow-up or leaves a
  lesson, and changes no rule; it is in the API, not on the page.
- A goal's prediction is stored and shown, but not yet scored: nothing compares
  predictions with results over many goals.
- No setting switches a single source off. A `source` goal is given up when
  its project is switched off or its source leaves the list Folio answers for.
- A goal steers only the choice of the next run. What acts on the record is
  that choice, the rests of sources and kinds of work, and the lessons a later
  coding agent and the idea step read. The scouts are plain Python and do not
  read lessons: a scout that proposes badly is rested, not improved.
- No proof of improvement beyond the counts shown. "Getting better" compares
  4 runs with the 4 before, in one cell; that is too few to rule out chance,
  and nothing is controlled for (harder proposals, another coding agent, a
  changed project). A lesson's worth rules out chance but controls nothing
  either: the other lessons in the same prompts, and a cell that got easier or
  harder since the lesson was written, count for or against it.
- An archived lesson stays archived. Nothing brings it back, and its counts
  are shown only in `GET /api/folio`, for the 20 lessons archived last: the
  page leaves them out, and the learning book marks them archived without the
  counts (it reads the 50 archived last next to its newest 200).
- A lesson whose runs are few is slow to judge: after the second look each
  bar is half the one before, and a short world or a short history gives few
  runs to pass it. In the world `planted_lessons` (seeds 1 to 20, with the
  choice of #2346) the misleading note is archived in 9 of the 20, at its
  first or second look, and the good note in none. In the other 11 the note
  has 24 to 61 runs with it by the end and its runs without it are few, or
  even after 16 runs with it the split is not rarer than the bar. When every
  later run of a lesson's cell holds it, its *without* side stays the runs
  from before it. Nothing yet holds a lesson back from some runs of its cell
  to give it runs to be compared with.
- The answers about worth steer nothing but the rest of a kind of goal: the
  choice of the next run does not read them, and no cell rests for them. While
  a kind of goal rests, no goal of that kind opens, so none puts its runs first.
- The Folio page does not show the decision log; only its counts reach
  Self-improvement, through the rule learner's gate.

## Tests

`tests/unit/folio/`: a scripted coding agent and a fake GitHub on real git
repositories. No model is asked and nothing reaches the network.
Folio's own rules are tested on decision logs built in the test, one test per
rule with a stand-in for the kernel's sequential test (`test_folio_policy_rules.py`,
the `folio-mutants` gate's area `policy`), end to end with the kernel's own test
and the app's whole gate (`test_folio_policy.py`), and in the simulated world
(`test_folio_policy_world.py`: a policy that games the metric is refused, the
learner never proposes one, and where no value is truly better none is let in).
The capability map is tested on a small Go service and on real git
repositories built for each rule (`test_capabilities.py`), its collectors one
at a time (`test_reachable.py`); its mutants in the `folio-mutants` gate (area
`map`) are judged by those two files.
The question about worth is tested on a fake clock (`test_folio_worth.py`):
nine weeks of passes every three hours ask no more than one question in any
7 days, an unanswered question counts nowhere, and two "not worth it" in a row
rest the kind of goal. Its constants are pinned as "Was it worth it?" writes
them (7 days, 3 days, 14 days, 28 days, 1,000 characters); Folio's own pass
asks about a run merged 14 days less a millisecond ago and not about one merged
14 days ago; a pass while nothing qualifies is counted in SQLite's own steps:
ten times the history takes about as many; and a `folio.db` from before the
two indexes gets them when it is opened. "Stop asking" and Folio's pass meet
on a watched lock, not by chance: the switch lands the first moment the pass,
writing its question, holds the store's lock no more, and the pass comes in
the first moment the switch, having ended the open question, holds it no
more. A question about a goal is tried for every kind of goal, ended either
way that reaches its target, and one about a run for three cells. Every
sentence of "Was it worth it?" and of its page in the user guide has an entry
in `worth_rules.py` naming the tests that guard it and the mutants they kill,
or why it has none; `test_folio_worth_rules.py` fails for a sentence without
one, and for an entry whose test or mutant is gone. Its mutants are in the
`folio-mutants` gate (area `worth`).

`tests/folio_world/` with `tests/unit/folio/test_folio_world_*.py`: the
verification harness. Folio's own choice, goal, record, lesson, build and judge
code runs for thousands of steps against a simulated project whose kinds of
work have a planted nature (learnable, noise, mastered, decaying, impossible),
on a simulated clock and a seed. A world has no free seat for the reviewer of
a missed goal; each cause, the evidence rule and the seat are tested with a
scripted reviewer in `test_folio_autopsy.py`, whose mutants (area `autopsy`)
it judges. One scenario per roadmap property, baselines a
new choice rule must beat, property tests for the rules of this page, and a
mutation check (`scripts/ci/folio_mutation_check.py`, the `folio-mutants` gate)
that plants faults in a copy of `dodaios/folio/` and fails unless the harness
catches each. How to add a scenario or a mutant, and why the margins are what
they are: [folio-verification.md](folio-verification.md).
