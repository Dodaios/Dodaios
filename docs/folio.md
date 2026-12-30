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
  are full. No daily discovery quota applies. A model call of research, the
  capability map, the charter or the opportunity round may run as long as the
  slowest seat it waits for needs, a local model on a CPU alone: the self-build
  loop's two minutes, and the time to read its prompt at 20 tokens a second (3
  characters a token) and to write its whole budget at 5 (`capacity.seconds_for`). <!-- rule: opportunities.call-time-fits-the-slowest-seat -->
  That time travels with the call (`BrainRequest.timeout_s`, set by
  `self_build.brain.ask_seat`) to every seat `brain.seats` can pick, so no seat
  gives up earlier at its own default: <!-- rule: opportunities.call-time-reaches-the-seat --> a local server (Ollama, or any
  OpenAI-compatible one) may stay silent that long while its model reads, in
  place of its 120 s read limit, while connecting to it still fails within 2 s; <!-- rule: opportunities.local-seat-may-stay-silent -->
  a subscription CLI's turn may run that long in place of its own 90 to 120 s
  cap. <!-- rule: opportunities.subscription-turn-may-run --> A faster seat answers sooner; one that stopped is given up after that
  time. Every other caller of a model names no time and keeps each provider's
  own limits. <!-- rule: opportunities.other-callers-keep-their-limits -->
  An empty round waits for new evidence and periodically checks for outside
  developments. The separate daily limit for starting automatic builds still
  applies.
- Research has a second kind of investigation, the opportunity round: capabilities
  the project does not have yet, from outside its code ("Opportunities", below).
  It takes the slot of a discovery when one is due. <!-- rule: opportunities.round-takes-a-discovery-slot -->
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

One SQLite file in the data directory; no embeddings, no vector index.

| Table | Holds |
| --- | --- |
| `projects` | the person's choice, the mode, the activity reading |
| `capabilities` | what the project can do today: a job, its area and the evidence, at a revision |
| `capability_surfaces` | the reachable surfaces already put to a model, so each is asked about once |
| `charters` | per project: the confirmed charter, what waits for the person, and what the last draft read (`charter.py` owns this table) |
| `opportunities` | candidate capabilities of the opportunity rounds: source, move, job, evidence, and how each ended (refused with the limit or rule, duplicate of what, passed, chosen) (`opportunities.py` owns this table) |
| `investigations` | resumable questions, checked revisions, evidence, decisions and stage results |
| `proposals` | the proposed work with its prompt, hypothesis, measure and objection |
| `runs` | branch, thread, checks, critic verdict, pull request; `explored` when the run was drawn by lot |
| `journal` | one dated line per step of a run |
| `checks` | reusable checks |
| `lessons` | what failed, declined, closed, rejected and corrected runs taught, what such a run still established, and what a missed goal says |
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
front of the next agent that works on something similar in that project.
There are two kinds, and the prompt lists them under two headings:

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

**Runs from earlier versions.** When the file opens, a run an earlier version
wrote down as failed because the agent changed nothing is read as declined.
One written down as failed because the coding CLI kept failing is read as
stopped: its proposal is offered again and its lesson is dropped (`store.py`,
`_adopt_declined` and `_adopt_crashed`). Lessons written before there were two
kinds are warnings; nothing is derived for runs that ended before.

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
level of a proposal. Per cell the record counts the runs that came to an end:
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
cell, read from the project's 400 newest runs (`record.RUNS_READ`), in every
project that is switched on. A settled run, in either list, is an entry of the
history: it comes without its journal and the review facts (`tests`,
`changed`, `critic`; `REVIEW_FACTS` in `loop.py`), which only the detail of
work in hand or in review shows, and its journal is not read. It keeps every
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

A kind of goal the person called "not worth it" twice in a row is **rested**
in its project (see the next section): while it rests, Folio opens no goal of
that kind. A goal of that kind that is already open stays open; its bet
stands. While the level kind rests, a level goal is not `superseded` when the
project falls a level: no goal for the new level takes its place, so it stays
open.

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
Only no seat answering makes the whole pass wait, as it does for research:
for the person while their own sessions alone kept every seat from answering
(a seat theirs, or taken half way), and otherwise, a free seat that gave
nothing even while another is the person's, the loop backs off. <!-- rule: map.no-seat-makes-the-pass-wait --> A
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
holds weighs the most, because it is what a new job brings. `N` counts as at
least 2, since one entry alone holds every word it has and cannot tell a word
that names its job from one every job would have. <!-- rule: map.one-entry-weighs-as-one-of-two --> So a sentence about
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
for a waiting amendment. The opportunity round reads it ("Opportunities",
below): it runs only for a project whose charter is in force, and checks every
candidate against its limits. Proposals from the other sources are not checked
against it.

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
itself. When no seat answers the draft, nothing is noted and the pass waits as
for research: for the person when only their own sessions kept every seat
from answering, else the loop backs off, and the draft is asked for again
after it.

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

## Opportunities (`opportunities.py`)

Every other source of proposals looks at what exists (issues, untested files,
TODO notes), and a model asked "what is missing here" returns variants of what
it reads. The opportunity round proposes capabilities the project does not have
yet, from four other inputs, and names one way of varying for every candidate.

**Sources**, one per candidate:

| Source | What it starts from | Its evidence |
| --- | --- | --- |
| `need` | what the person does again and again by hand or works around: their own coding threads in the project (Folio's own never count), the requests the self-build loop counted more than once, the open issues they wrote (an issue with no author, or a GitHub that names no login, is nobody's) | only refs to those items: a candidate that cites anything else, a stranger's issue, the map or a public reading, or nothing, is refused (`need_not_person`, with up to 8 of the refs that are not the person's) <!-- rule: opportunities.need-is-the-persons-own --> <!-- rule: opportunities.need-never-folios-own-threads --> <!-- rule: opportunities.need-counted-more-than-once --> <!-- rule: opportunities.need-nobody-without-an-author --> <!-- rule: opportunities.need-refusal-names-8-refs --> |
| `adjacent` | two capabilities on the map that together give a third | two different current entries of the map (`adjacent_no_pair`) <!-- rule: opportunities.adjacent-two-current-entries --> |
| `outside` | public primary sources read through `sources.py` | a reading of this round that had text (`outside_no_source`) <!-- rule: opportunities.outside-a-reading-with-text --> |
| `transfer` | how another field solves the same job | the field it borrows from (`transfer_no_field`) <!-- rule: opportunities.transfer-names-a-field --> |

**Moves**, one per candidate: `combine`, `transfer`, `invert` (turn one of the
charter's principles around, named by number from 1, whatever the source; never
a hard limit, and a principle the person also wrote as a limit, in any letter
case or spacing, cannot be inverted: `invert_no_principle`, `invert_limit`), <!-- rule: opportunities.invert-names-a-principle --> <!-- rule: opportunities.invert-never-a-limit -->
`remove` (what could go away), `automate` (a job done by hand), `serve` (a new
situation or audience).

Every ref a candidate cites is checked against its rule; <!-- rule: opportunities.every-ref-checked --> its evidence keeps the
first 8 that hold, each with what it is (the thread, request or issue, the
map's job, the reading's address). <!-- rule: opportunities.evidence-keeps-8 -->

**A round** is a few model calls, each under the background policy on the path
research uses (`investigate.answer`: a subscription or a local model, never a
per-token key, yielding to the person's own sessions): <!-- rule: opportunities.round-yields-to-the-person --> the proposal, one
judgement per 48 candidate-limit pairs, <!-- rule: opportunities.judgement-48-pairs-a-call --> and, when a candidate crossed a limit,
one reshaping and a judgement of the reshaped ones; a candidate a judgement
left unanswered is asked about in one more. A round of 24 candidates against
two limits in which nothing crosses a limit and every answer is complete is
two calls; with reshaping, four. <!-- rule: opportunities.calls-of-a-round --> Every call's budget has room for the longest
answer in the asked form that Python reads (600 tokens for its frame, and per
entry at about 3 characters a token: 340 for a candidate, 140 for a verdict
with a reason of 240 characters, 200 for a reshaped candidate), so no such
answer is cut off, <!-- rule: opportunities.budget-room-for-the-longest-answer --> and the time a local model on a CPU alone needs to write it
(the proposal's 8,760 tokens at 5 a second; see "Investigations" above), and
that time reaches the local server itself, so a round finishes on a headless
server with no subscription whose model reads at least 20 tokens a second and
writes at least 5. <!-- rule: opportunities.round-finishes-on-a-slow-local-model -->

1. One call writes many cheap candidates: at most 6 per source, 24 in all, <!-- rule: opportunities.six-a-source-24-in-all --> each
   a job in at most 12 words and one or two sentences. It is shown the
   charter (its principles numbered from 1), <!-- rule: opportunities.proposal-shown-the-charter --> 60 of the map's current jobs (by
   area), <!-- rule: opportunities.proposal-shown-60-map-jobs --> up to 20 each of the person's threads, counted requests and issues, <!-- rule: opportunities.proposal-shown-20-of-each-need -->
   the public readings (2,000 characters of each) <!-- rule: opportunities.proposal-shown-2000-characters --> and the jobs of the 40 newest
   earlier candidates that count for novelty (step 4). <!-- rule: opportunities.proposal-shown-40-earlier-jobs --> Every entry of the answer
   is read (its budget bounds it): a source's entries beyond its 6 are left out,
   and what cannot be read (no known source or move, no job or text), wherever
   it stands, is counted, not stored; <!-- rule: opportunities.every-entry-read --> a job, text and field are cut at 160, 320
   and 80 characters. <!-- rule: opportunities.job-text-field-cut -->
2. Python checks the evidence rule of each source and move (above).
3. **The charter.** A call judges the remaining candidates against every hard
   limit, at most 48 candidate-limit pairs to a call (24 candidates against two
   limits in one call, against six limits in three). Python keeps a limit as
   passed only where the answer says, for that candidate and that limit, that
   it does not cross it, and nowhere says otherwise: a limit the answer
   anywhere says is crossed is crossed. <!-- rule: opportunities.crossed-anywhere-is-crossed --> A verdict
   left out, or anything but a plain `true` or `false`, is unanswered: it does
   not pass the limit, and it is not a crossing either. <!-- rule: opportunities.limit-passed-only-on-false --> A candidate that
   crosses a limit is kept in the table as refused, with the limit named
   (`reason.limit`, all crossed in `reason.limits`, any left unanswered in
   `reason.unanswered`). <!-- rule: opportunities.crossing-refused-naming-the-limit --> A candidate the judgement left unanswered, and named
   no crossing for, is asked about once more; <!-- rule: opportunities.unanswered-asked-once-more --> if it is still unanswered it is
   refused as `unjudged`, with the limits left unanswered and none named as
   crossed. <!-- rule: opportunities.still-unanswered-is-unjudged --> An answer that says nothing plain at all (prose, cut off before its
   first verdict, numbers written as text) could not be read: every candidate
   it was asked about is asked about once more. <!-- rule: opportunities.unreadable-judgement-asked-again --> What a readable answer said
   stands when the one asked once more cannot be read (a candidate it left out
   is `unjudged`); <!-- rule: opportunities.readable-answer-stands --> a candidate for which neither answer could be read was never
   judged, and the round could not finish (below). <!-- rule: opportunities.never-judged-round-cannot-finish --> One call reshapes the
   candidates refused for a named limit ("the same job without crossing this
   limit"), and the reshaped ones are judged again against every limit, asked
   once more the same way: <!-- rule: opportunities.reshaped-and-judged-again --> anything but a plain pass of every limit is a
   second refusal, and a second refusal is final (`reason.final`), <!-- rule: opportunities.second-refusal-final --> as is a
   refusal whose reshaping the answer left out or declined. <!-- rule: opportunities.reshaping-left-out-is-final --> An entry of the
   reshaping is placed by its number alone, a plain integer naming a refused
   candidate. <!-- rule: opportunities.reshaping-placed-by-its-number --> A placed entry with a job and a text is that candidate's
   reshaping; one that leaves both empty, null or out declines it, as if it
   were left out. <!-- rule: opportunities.reshaping-declined-by-empty-job-and-text --> Any other entry (no such number; a job without a text, or
   the reverse; a job or text that is not a string) is counted as unreadable
   and reshapes nothing, so that refusal is final too. <!-- rule: opportunities.other-reshaping-entry-unreadable --> A reshaping that is not
   JSON, is cut off, or none of whose entries can be placed (numbers written
   as text, say) left nothing out: it could not be read (below). <!-- rule: opportunities.unreadable-reshaping-not-a-round --> The reshaped
   candidate keeps its source, move and evidence and names the one it
   reshapes (`reshaped_from`). <!-- rule: opportunities.reshaped-keeps-its-evidence -->
   A charter without limits needs no judgement. <!-- rule: opportunities.no-limits-no-judgement -->
4. **Novelty**, in Python, by the map's own word measure (the weighted score of
   `CapabilityMap.nearest`, a word weighing as there): the distance (1 minus the
   score) of the candidate's job to the nearest of all the map's current entries
   (each by its job and area, weighed among the current entries; a stale entry
   is a capability the project lost and does not count, however near it is), <!-- rule: opportunities.novelty-against-the-current-map --> <!-- rule: opportunities.lost-capability-does-not-count -->
   and to the nearest earlier candidate of the project that counts, of any
   round, or a candidate that passed earlier in the same round (weighed among
   the candidates' jobs). <!-- rule: opportunities.novelty-against-earlier-candidates --> An earlier candidate counts unless it was refused for
   anything but crossing a hard limit: one an evidence rule refused or no
   judgement could judge (`unjudged`) was never judged as an idea, so it may
   come again, founded; a duplicate, one that passed and one the charter
   refused for crossing a limit count. <!-- rule: opportunities.which-earlier-candidates-count --> The distance is kept to three places,
   and one kept below 0.4 is a duplicate, with what it restates. <!-- rule: opportunities.duplicate-below-0-4 --> On the map of
   the tests' three jobs "export a board as a PDF file" is 0.3 from "export a
   board to a file", a duplicate, and "share a board with a link" 0.513 from
   "share a board with someone", new; held alone, each of those jobs is 0.301
   and 0.473 from them. A candidate's words are split once, when it is stored,
   and later rounds read them with it; <!-- rule: opportunities.words-split-once --> a measure takes the job's words the
   weightiest first and stops once no job left could be nearer, so a job that
   shares only words most jobs hold is not scored once a nearer one is found. <!-- rule: opportunities.measure-stops-when-none-can-be-nearer -->
   A round still reads every earlier candidate of the project, so its cost
   grows with the history, once a week, in a worker thread.
5. **Spread first.** What passes is ranked: a candidate whose source and move
   no candidate before it has, then one with a new source, then one with a new
   move; among equals the more distant. <!-- rule: opportunities.spread-first --> At most 3 are `chosen`, no two from the
   same source and move; <!-- rule: opportunities.three-chosen-no-two-alike --> they are what the next step, feature bets, may draft
   a case from (`opportunities.chosen`). <!-- rule: opportunities.bets-read-the-chosen --> The rest stay `passed`.

The round is written to `folio.db` at once, at its end, in one transaction:
its rows, its summary, the subject it read and the end of any wait. <!-- rule: opportunities.written-at-once-in-one-transaction --> A round
that stops half way (no seat answered, the loop needed the seat), or fails
while it is written, leaves nothing. <!-- rule: opportunities.half-way-round-leaves-nothing --> Nor does an answer that cannot be read: a
proposal that is not JSON, cut off, or of which no entry can be read; a
judgement as above; a reshaping as above. It is not a round in which the
model proposed nothing, the judge refused everything or no reshaping came
back, so nothing is counted and the week is not used up. <!-- rule: opportunities.unreadable-answer-is-not-a-round -->
Everything a round reads of `folio.db` and every word it scores runs off the
event loop. <!-- rule: opportunities.off-the-event-loop -->

**When a round runs.** In the slot of a research pass, when no investigation
has a step to take and no waiting idea is to be adopted, for a project whose charter is in force, <!-- rule: opportunities.runs-when-research-has-nothing-to-take --> <!-- rule: opportunities.runs-with-a-charter-in-force --> whose capability
map is complete (no surface waits to be sorted, since novelty is measured
against it), <!-- rule: opportunities.runs-with-a-complete-map --> with room in its build queue (fewer than 8 proposals waiting), <!-- rule: opportunities.runs-with-room-in-the-queue --> and
with a model seat free; <!-- rule: opportunities.runs-with-a-free-seat --> at most once in 7 days per project. <!-- rule: opportunities.once-in-7-days --> Otherwise nothing
runs, nothing is stored and nothing is logged as a failure; research goes on
with a discovery.

**A round that could not finish** (no seat answered half way, say a local
model that cannot write the proposal in time or a subscription at its limit,
or an answer could not be read) waits an hour before it
runs again; the wait doubles with every such round in a row, up to a day, and
a round that finishes ends the wait. <!-- rule: opportunities.wait-an-hour-doubling-to-a-day --> The passes in between go to discovery, so
the large proposal call is not repeated every pass and discovery is not
starved. <!-- rule: opportunities.passes-in-between-go-to-discovery --> When no seat answered, the loop is told as well: research backs off
as for a discovery the seat did not answer. <!-- rule: opportunities.loop-backs-off-when-no-seat-answered --> A seat that was free and gave
nothing counts as no seat answering even while another seat is the person's
(they code on their subscription while the local model cannot finish): waiting
for them would repeat, every pass, the call the free seat could not answer. <!-- rule: opportunities.free-seat-that-gave-nothing-is-no-answer -->
Only when the person's own sessions alone kept every seat from answering (a
seat theirs, or taken half way) does the loop wait for them, as for any
research step, with the round still due. <!-- rule: opportunities.waits-for-the-person-only -->

**No private word in a public search.** The `outside` source reads one public
subject per round, a name of the fixed list in `sources.py`: one this project's
research chose before, else any, the one read longest ago first. <!-- rule: opportunities.one-public-subject-longest-ago-first --> The subject is
chosen in Python; no project name, path, thread or issue text is ever part of
it, and `sources.passages` refuses any other subject. <!-- rule: opportunities.no-private-word-in-a-search --> The person's threads,
issues and counted requests reach only the model call.

`GET /api/folio` carries `opportunities`, one entry per project that is
switched on: `{project, round, next_ms, candidates}`. <!-- rule: opportunities.page-per-switched-on-project -->

- `project`: the project's key.
- `round`: the newest round's summary, `null` before the first: `id`,
  `project`, `at_ms`, `subject` (the public subject read), `calls` (model
  calls made), `written` (candidates read from the proposal), and how each of
  them ended, `refused`, `duplicate`, `passed`, `chosen`, which add up to
  `written` (a reshaped one counts as its reshaping ended); `reshaped` (how
  many were reshaped) and `unreadable` (entries of the proposal and of the
  reshaping that could not be read, not stored). <!-- rule: opportunities.round-summary-counts -->
- `next_ms`: the earliest time the next round may run as far as the week and the
  wait of a round that could not finish go; a time at or before now means they let
  it run now. The end of a wait stays once it has passed, so a project whose first
  round could not finish gives that time, not 0: it is 0 only while no round ran
  and none had to wait. <!-- rule: opportunities.next-ms-earliest-time -->
- `candidates`: the newest round's rows, at most 60: every one that passed by
  its rank (the chosen are its top), then the rest in the order written. <!-- rule: opportunities.page-candidates-ranked-then-written --> Each
  has `id`, `project`, `round` (the round's id), `source`, `move`, `job` and
  `title` (the same words: the bets read `title`), `text`, `evidence`
  (`[{ref, text}]`), `detail` (`field` of a transfer, `inverts` and
  `principle` of an invert, `subject` of an outside), `state` (`refused`, `duplicate`, `passed`, `chosen`), `reason`
  (`{}` while it passes; else its `code`: an evidence rule's, `need_not_person`
  with `refs`, `invert_limit` with the `limit` it would invert, `limit` with
  `limit`, `limits`, `why`, `final`, `reshaped_into` and any `unanswered`,
  `unjudged` with `unanswered` and `final` (always true: no limit is named to
  reshape it around), or `duplicate` with `of`, `id`, `job` and
  `distance`), `reshaped_from` (the id it reshapes, or empty), `distance`
  (0 to 1, to the nearest of what it was measured against; `null` for one
  refused before it was measured), `rank` (its place among what passed, from
  1; 0 when it did not pass) and `at_ms`. <!-- rule: opportunities.page-candidate-fields -->

There is no page for it yet.

Limits fixed in code (`opportunities.py`): 6 candidates per source and 24 per
round, 320 characters of text, 160 of job and 80 of a field, 8 refs kept as
evidence (every ref checked), 240 characters of a judgement's reason, 48
candidate-limit pairs per judgement call, call budgets of 600 tokens and 340
per candidate (8,760 for the proposal), 140 per pair, 200 per reshaped
candidate, a call's time of two minutes and what a local model reading 20 and
writing 5 tokens a second needs, a duplicate below a distance of 0.4 (kept to
three places), 3 chosen, one round in 7 days, a round that could not finish
again after an hour, doubling up to a day, 20
need items of each kind, a request counted at least twice, 60 capabilities and
40 earlier jobs shown (novelty measured against all of them), 2,000 characters
of a public reading, 60 candidates on the page. None of them is a surface a
learner can change (`dodaios/self_change/surfaces.py`). <!-- rule: opportunities.limits-fixed-in-code -->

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
- Only the opportunity round is checked against the charter; proposals from
  the other sources are not. The charter's lines are not checked for
  instruction-like wording either; the person reads every line before it counts.
- Whether a candidate crosses a hard limit is a model's judgement; Python only
  refuses what the judgement does not clear. Novelty is measured by words, so a
  restatement in other words is not caught as a duplicate.
- Chosen opportunities do not become anything yet: drafting a feature bet from
  one is the next step (#2359). There is no page for them (#2360).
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
  changed project).
- The answers about worth steer nothing but the rest of a kind of goal: the
  choice of the next run does not read them, and no cell rests for them. While
  a kind of goal rests, no goal of that kind opens, so none puts its runs first.
- The decision log is written and can be replayed, but nothing replays it on
  its own and the page does not show it: no other rule is judged on it yet.

## Tests

`tests/unit/folio/`: a scripted coding agent and a fake GitHub on real git
repositories. No model is asked and nothing reaches the network.
The capability map is tested on a small Go service and on real git
repositories built for each rule (`test_capabilities.py`), its collectors one
at a time (`test_reachable.py`); its mutants in the `folio-mutants` gate (area
`map`) are judged by those two files. The opportunity round is tested on real
git repositories with the test world's GitHub and a scripted model and public
search (`test_opportunities.py`); its mutants (area `opportunities`) are judged
by that file, and the two of the seat rule in `capacity.py` it shares with
research by `test_research.py`.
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
on a simulated clock and a seed. One scenario per roadmap property, baselines a
new choice rule must beat, property tests for the rules of this page, and a
mutation check (`scripts/ci/folio_mutation_check.py`, the `folio-mutants` gate)
that plants faults in a copy of `dodaios/folio/` and fails unless the harness
catches each. How to add a scenario or a mutant, and why the margins are what
they are: [folio-verification.md](folio-verification.md).
