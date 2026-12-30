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
| `lessons` | what failed, declined, closed, rejected and corrected runs taught, what such a run still established, and what a missed goal says; per lesson the kind of work it was learned in, the run it came from, how many prompts held it and the kinds of work of their runs, how many runs its prompts were sent to, the verdict of its last look and how many of those its next one takes, and whether it is active or archived |
| `cell_ends`, `lesson_ends`, `run_ends`, `lesson_runs` | what a lesson is judged by, counted as runs end: per kind of work its settled runs; per lesson and kind of work the runs that held it, the runs from before it with no record of their prompt, and the run it came from; per ended run, in the order runs were opened, its kind of work and whether it merged as built; per lesson the runs its prompts were sent to, in the order they were opened (`lesson_worth.py`) |
| `rests` | a source Folio starts nothing from for a while: since when, until when, the counts behind it |
| `goals` | the goals Folio set itself, open and ended: what each asks, why it was opened, what Folio expected, its guardrails, its result and the reason it ended |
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
failures of its own as stopped on every open; that is left to main.) Lessons written before there were two
kinds are warnings; nothing is derived for runs that ended before. A run
written before runs kept their kind of work takes it from its proposal (one
whose proposal is gone has none). A lesson written before lessons had a kind of
work takes it from the run it came from (one without a run applies to the whole
project), and starts active with no uses, shown nowhere: what earlier prompts
held was never written down.

## The level

A project's level, 1 to 4, is counted from its record (`capability.py`), not
claimed: 1 an isolated fix, test or clean-up; 2 a small feature; 3 a prototype
or a change across modules; 4 an architecture change. A project rises past a
level once 3 of its last 5 settled runs at that level were merged as built and
at most 1 of them failed or was closed. A run the person changed before
merging is not "as built". A declined run is not counted at all. The page
shows the counts, never a bare percentage.

## What Folio learns from its own work

All of it is counting over settled runs and decided proposals in `folio.db`.
No model is asked, and nothing is estimated. A run that was stopped or held
is not an end (its proposal is offered again) and is never counted.

### The record (`record.py`)

A **cell** is one kind of work in one project: the source, the kind and the
level of a proposal. A run is of the cell its proposal had when the run opened,
kept with the run (`runs.cell`): a counter-check that changes the proposal's
kind or level after that changes the proposal, not the run. The record, the
choice of the next run, the level and the lessons all file a run by that cell.
Per cell the record counts the runs that came to an end:
merged unchanged ("clean"), merged after the person changed it, closed or
rejected, failed, declined, and the median number of follow-up orders.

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
cell, read from the project's 400 newest runs (`record.RUNS_READ`). A settled
run, in either list, is an entry of the history: it comes without its journal
and the review facts (`tests`, `changed`, `critic`; `REVIEW_FACTS` in
`loop.py`), which only the detail of work in hand or in review shows, and its
journal is not read.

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
**rested**: for 14 days Folio starts none of its proposals by itself. They
still show, with that sentence, and the person can seal them. "Decided" means
the proposal reached an end: merged, closed, rejected, failed, declined or
discarded. A merge of one of the source's proposals ends the rest at once;
otherwise it runs out after the 14 days, and the same three proposals never
begin a second one. The page says since when, until when and why, with the
counts. The person's own ideas are never rested.

### Goals Folio sets itself (`goals.py`)

Folio writes its own goals from the record, by fixed rules, at most 2 open
per project:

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
| `trigger` | Why the goal was opened: `{"kind", "runs", "proposals"}`. `kind` is the observation (`below_top_level`, `unwanted_proposals`, `many_follow_ups`); `runs` and `proposals` are the ids behind it: the runs the rule looked at, or the proposals that were declined or discarded. |
| `prediction` | What Folio expects the goal's metric to be over its window: `{"value", "span", "so_far", "too_few", "needed"}`, read as "expects `value` of `span`; so far here `so_far.value` of `so_far.counted`" ("expects 3 of 5; so far here 4 of 9"). It comes from counts only, no model: the share in the record so far applied to the window and rounded to a whole run or proposal; for the median of follow-up orders, the median so far. The record is every counted run at that level, every decided proposal of that source, or every settled run of the project. With fewer than 3 (`needed`) in the record, `value` is `null` and `too_few` is true: too few to say. |
| `guardrails` | Metrics that must not get worse while the goal is open: `[{"metric", "baseline"}]`, the baseline counted over the last `span` runs or proposals before the goal. |
| `parents` | The goals or lessons the goal came from: `[{"kind": "goal" or "lesson", "id"}]`. Today only a goal that replaced another one names a parent. |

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
| `missed` | the window is full and the target was not reached | `target_missed` | yes |
| `given_up` | the window can no longer be filled: the person switched the project off (`project_off`), the project is gone from the library (`project_gone`), or the source is no longer one Folio answers for (`source_off`) | as named | no |
| `superseded` | another goal replaced it: the project fell below the level the goal counts, so the goal for the level it is at now took its place | `level_fell`, with `by`: the id of the new goal | no |

`given_up` and `superseded` leave no lesson: nothing was measured to the end.
A project that is only inactive for a while keeps its goals open.

What a goal is measured with is fixed in `goals.py` (`METRICS`, `measure`,
`guard`). A goal names a metric and nothing more; no field of a goal changes
how the metric is counted.

`GET /api/folio` carries every goal with these fields next to the ones it had
(`trigger`, `prediction`, `parents`, `reason`, and `guardrails` as
`[{"metric", "baseline", "reading", "fell", "too_few"}]`, `reading` being the
metric over the window so far or at the end). A goal from a `folio.db` written
before this reads with the fields empty; the file is migrated in one step when
it is opened and loses nothing.

A goal is a measurement Folio commits to before the runs happen. What it
changes is the choice of the next run: a proposal that counts toward an open
goal of its project starts first (below).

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
counts, not the newest 400 runs and 800 proposals one reading of the record
takes in (`record.RUNS_READ`, `record.PROPOSALS_READ`). The page reads no run; a <!-- rule: lessons.d3-caps -->
look reads the kept ends of its own runs and of the runs opened after the last
of them, and the rows of the runs still under way, all under one hold of the
store's lock (`FolioStore.look_counts`), and the page reads a lesson's counts <!-- rule: lessons.reads-no-history -->
under one hold too (`kept_counts`): a run that ends meanwhile, Folio's pass
running in a worker thread while the event loop ends runs, is in all of what
they read or in none. A run's end reads the lessons it counts for by index <!-- rule: lessons.one-moment --> <!-- rule: lessons.page-one-moment -->
(`lessons(run)`, `lessons(project, ts_ms)`), never the whole table. <!-- rule: lessons.run-end-by-index -->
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
does not drift, measured under 1 in 20.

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
`surroundings` leaves no lesson: nothing about the work explains it. Not
built yet: a missed goal has no cause until its autopsy (#2348) gives it one,
and that is where the rule is kept (the autopsy writes the goal's lesson only
for the other causes). Until then every missed goal leaves its lesson. <!-- rule: lessons.never-written -->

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
| lessons.never-written | `tests/unit/folio/test_folio_world_scenarios.py::test_goals_end_as_the_doc_says` | miss-teaches-nothing |
| lessons.api-listed | `tests/unit/folio/test_lesson_worth.py::test_get_api_folio_shows_an_archived_lesson_behind_more_newer_lessons_than_it_lists` | archived-lessons-not-listed |
| lessons.archived-listed-by-age | `tests/unit/folio/test_lesson_worth.py::test_the_lessons_archived_last_are_listed_however_old` | archived-listed-by-age |
| lessons.api-worth | `tests/unit/folio/test_lesson_worth.py::test_get_api_folio_names_the_last_look_and_keeps_its_verdict_until_the_next` | page-reads-no-cells |
| lessons.page-active-only | none: the page's filter is TypeScript (`views/folio/words.ts`), checked by `FolioView.test.tsx`; the mutation check mutates Python only | none |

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
   from the committed tree at one revision (`git ls-tree`, `git grep`), never
   from the working tree. The collectors are small and generic: Markdown
   headings down to the third level (not changelogs, licences or decision
   records); the shell blocks of a README; the scripts
   of `package.json` and `pyproject.toml`, `make` and `just` targets;
   sub-commands and routes found by one simple pattern per language (Python,
   JavaScript and TypeScript, Go, Ruby, Java and Kotlin, PHP, Rust, C#); the
   top-level names of settings files and example environment files; and page
   files by the folder they lie in. Tests, dependencies and build output are
   left out. A repository in a language no pattern knows yields a shorter
   list, never an error. At most 120 surfaces of each kind are put to a model.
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
   revision, and every route, command, setting or heading must be declared in
   its file there. An entry with missing evidence is refused. An answer that
   cannot be read is asked again, and after 3 unreadable answers that batch of
   surfaces is left out.

Each surface is put to a model once. **At a new revision** Python collects
again and checks every entry. An evidence item is gone when its file is gone.
A route, command, setting or heading is still there while its file is byte for
byte the one it was last seen in (git's object id); a file that changed is
read again on its own, whatever the collectors leave out of the whole tree
(they read at most 40 READMEs, manifests or settings files, the shallowest
first), and the item is gone when the file no longer declares it. An entry is
**current** exactly while some of its evidence is there, else **stale**; a
stale entry is checked again at every later revision and is current again when
its evidence returns or a round attaches new evidence to it. An entry keeps at
most 24 evidence items, what is there before what is gone, so the cap only
ever drops what is gone. Only surfaces that are new cost a model call.

**When git cannot read the tree** (a timeout, a missing object in a partial
clone, no git), nothing is concluded from it: no entry changes, the revision is
not noted as surveyed, and it is surveyed again. "Nothing found" is only ever
git's own answer that nothing matched. A map step that fails for this or any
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

`nearest(store, project, text)` returns the entries closest to a text by words,
current and stale ones, each with its state and a score from 0 to 1: a
weighted Dice coefficient over the words of the job and its area. Function
words (English, German, Spanish, Portuguese), words under three letters and
bare numbers do not count; English plural, `-ing` and `-ed` endings are taken
off; scripts written without spaces (Chinese, Japanese, Korean) are read as
pairs of characters. A word weighs `log(1 + (N - n + 0.5) / (n + 0.5))` when
`n` of the project's `N` entries hold it, so a word every entry holds says
almost nothing. Nothing scored under 0.15 is returned: an empty list means no
entry shares a word that tells jobs apart. It is scored in Python over the
project's list rather than with SQLite FTS5: the answer is the same on every
SQLite build and platform, the weights need the whole list anyway, and FTS5's
`bm25` gives no weight at all to a word held by half of a small map.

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
folder `adr`, `adrs` or `decisions`), and the agent instruction files the
brief knows. Only regular tracked files are read, by their blob. The files are
data in the call and cannot change its rules.

**The evidence rule** is the learning notebook's: every drafted line names a
file and quotes a passage of 12 characters or more, and Python looks that
passage up in the part of that file the model was shown (whitespace and letter
case aside). A line whose passage is not there is dropped (`grounded`). The
page says how many lines were kept, as "x of n", and which kinds of file were
not found. A project with none of the four gets a draft without lines that
says so, and no model is asked.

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
drafted line they removed, and leaves out a drafted line that rests on the
passage of a line they reworded. An edit and a confirmation carry the stamp of
what the person read; a charter that moved since is not touched. Every line
carries the time it got its present words (`at_ms`: the draft's time for a
drafted line, the edit's time for a line the person wrote or reworded), and
the page says when what waits was made (`changed_ms`).

**A changed revision** never rewrites a confirmed charter. When the files it
was read from changed, Folio may draft an amendment, at most once in 7 days
per project: a confirmed line stays word for word while its passage is still
in its file, a line whose passage is gone is proposed for removal, and lines
on new passages are proposed as additions. The amendment waits for the person
and can be discarded; the same files are not read a second time.

**When Folio drafts by itself.** Once per project, in the slot of a research
pass, after its step. After that a new draft is the person's to ask for on the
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
- Folio does not change its own rules. The thresholds above (3 in a row, 14
  days, 4 of 5, 6 without a clean merge, one start in five, the goal targets)
  are fixed in code; a missed goal leaves a lesson and nothing else. The
  choice's numbers were set against a simulated project, not measured on real
  ones.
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
- The decision log is written and can be replayed, but nothing replays it on
  its own and the page does not show it: no other rule is judged on it yet.

## Tests

`tests/unit/folio/`: a scripted coding agent and a fake GitHub on real git
repositories. No model is asked and nothing reaches the network.
The capability map is tested on a small Go service and on real git
repositories built for each rule (`test_capabilities.py`), its collectors one
at a time (`test_reachable.py`); its mutants in the `folio-mutants` gate (area
`map`) are judged by those two files.

`tests/folio_world/` with `tests/unit/folio/test_folio_world_*.py`: the
verification harness. Folio's own choice, goal, record, lesson, build and judge
code runs for thousands of steps against a simulated project whose kinds of
work have a planted nature (learnable, noise, mastered, decaying, impossible),
on a simulated clock and a seed. One scenario per roadmap property, baselines a
new choice rule must beat, property tests for the rules of this page, and a
mutation check (`scripts/ci/folio_mutation_check.py`, the `folio-mutants` gate)
that plants faults in a copy of `dodaios/folio/` and fails unless the harness
catches each. How to add a scenario or a mutant, and why the margins are what
they are: [folio-verification.md](folio-verification.md).
