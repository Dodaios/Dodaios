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
sets itself goals that can be measured, and starts next the kind of work it
knows least about. See "What Folio learns from its own work" below.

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
| 1 | the person seals a proposal | an open pull request, or a local branch, for review |
| 2 | Folio, by itself | the same: nothing is merged unseen |
| 3 | Folio, by itself | merged on the default branch once the checks pass |

In modes 2 and 3 a proposal still waits for the person's seal when it is above
the project's level (below), estimated as large, typed in by the person (so
they see the objection first), taken from team talk, from a source that is
rested (below), or when the project has no test command yet and
the proposal is not the one that sets one up. Folio starts at most four runs a
day per project by itself, and one run at a time. Which of the free proposals
starts is described under "Which run starts next".

### Nothing merges unseen (modes 1 and 2)

Folio opens a normal pull request, ready for review and not a draft, so the
repository's own pull request CI runs on its head and the person reviews a
change whose checks already ran. On every pass Folio switches auto-merge off
again if something switched it on, and it never merges before the person's
approval. This also holds for a pull request the coding agent opened by itself
because the repository's own instructions told it to land its work: Folio
finds it by its branch, also while the agent is still working, adopts it and
holds it; a draft the agent opened is marked ready for review once the work is
checked. The person merges it in the IDE's Pull request tab, which its row opens;
an approval through `POST /api/folio/runs/{id}/approve` merges it once its checks pass.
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

Only *passing* counts as a pass. A failing check goes back to the coding agent
as a follow-up order. An approval while the checks are not passing waits, and
the pull request is merged on a later pass once they pass.

### Mode 3 never bypasses a rule

A merge is asked for only when the checks on the pull request's head passed.
A project without CI of its own has no checks to wait for: there the change is
merged on its local proof once fifteen minutes showed that no check comes. A
project that has CI never merges on absent checks. When a branch protection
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
| `capabilities` | what the project can do today: a job, its area and the evidence, at a revision |
| `capability_surfaces` | the reachable surfaces already put to a model, so each is asked about once |
| `charters` | per project: the confirmed charter, what waits for the person, and what the last draft read (`charter.py` owns this table) |
| `investigations` | resumable questions, checked revisions, evidence, decisions and stage results |
| `proposals` | the proposed work with its prompt, hypothesis, measure and objection |
| `runs` | branch, thread, checks, critic verdict, pull request |
| `journal` | one dated line per step of a run |
| `checks` | reusable checks |
| `lessons` | what failed, declined, closed, rejected and corrected runs taught, what such a run still established, and what a missed goal says |
| `rests` | a source Folio starts nothing from for a while: since when, until when, the counts behind it |
| `goals` | the goals Folio set itself, open and ended: what each asks, why it was opened, what Folio expected, its guardrails, its result and the reason it ended |

**Reusable checks.** A `CHECK:` command that passed is stored as a candidate
with the folder its change lived in. When a change it passed is merged, the
check becomes active, whichever run named it first: every later change in that
folder is judged with it first. A stored command runs without a shell, only
when it starts with a known test or lint runner and holds no shell syntax. A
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
page is "x of n".

A cell is **mastered** once 4 of its last 5 settled runs were merged
unchanged (and it has 5).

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
you* (work to review, proposals to approve, goals Folio composed that wait for
the person to set them), *Pull requests* (runs in work),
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
counted ("Met · 5 of 5 runs"); a goal Folio composed also says so ("Met ·
composed by Dodaios · 5 of 5 runs"), and one that waits for the person says
that ("composed by Dodaios · waits for you to set it"). Nothing stands at its
right. Inside a section the newest row stands first, by that time. A check
carries no time in the contract and stands last.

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
for a cell, as `standing: "losing"` or `standing: "resting"`. `record.py` does
not send `standing` yet, so today those two states never appear; the page
works neither out by itself.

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
then the sources, then the follow-up orders. A rule opens no goal on a subject
and metric that an open goal, or a composed goal that waits for the person,
already holds (see "Goals Folio composes" below): one bet is counted, judged
and taught from once.

**Every goal is a sentence** of one grammar:
`<subject, metric, direction, target, window, guardrails>`.

| Part | Holds |
| --- | --- |
| subject | `project` (all its settled runs, or with a level such as `2` only the runs at that level), `cell` (one kind of work, `source/kind/level`), `source` (where proposals come from) or `folder` (the runs whose change touched a file under it at any depth, a path ending in `/`; `\` reads as `/`, and a file at the top of the repository is under no folder) |
| metric | a name from the registry below; nothing else can be counted |
| direction | the registry's: `at_least` or `at_most` |
| target | a whole number |
| window | how many runs or proposals that end after the goal opened are counted |
| guardrails | metrics that must not get worse: always the ones the metric implies, and any the sentence adds |

The three goals above are three such sentences, with the behaviour they always
had: the level goal is `<project at level N, clean_runs, at_least, 3, 5,
[median_nudges]>`, the source goal `<source, bad_proposals, at_most, 1, 4,
[started_proposals]>`, the follow-up goal `<project, median_nudges, at_most, 1,
5, [clean_runs]>`. No subject is the assistant's own permissions, budgets,
modes or accounts: the grammar has no word for them, a known subject cannot
name one as "which one", and no metric counts one. Only Folio's own work is
counted against it: the person's own ideas (source `person`) are no source and
no cell a goal may name, and a goal over proposals, whatever its subject,
counts only the proposals of Folio's own sources, as the source goal always
did. Over runs, a goal counts every run Folio built, the person's ideas
included, as the level and follow-up goals always did.

**The metric registry** (`metrics.py`) is code, not configuration. Each metric
has a name, a function over settled runs or decided proposals, a unit, a
direction, a shape (a count or a median) and the guardrails it implies:

| Metric | Counts | Unit | Direction | Guardrails |
| --- | --- | --- | --- | --- |
| `clean_runs` | runs merged as built (the person changed nothing first) | runs | at least | `median_nudges` |
| `corrected_runs` | runs merged after the person changed them | runs | at most | `clean_runs` |
| `median_nudges` | the median of follow-up orders per run | runs | at most | `clean_runs` |
| `declined_runs` | runs the coding agent declined | runs | at most | `clean_runs` |
| `failing_check_runs` | runs whose checks failed on the pull request at least once | runs | at most | `clean_runs` |
| `median_settle_hours` | the median of whole hours from a run's start to its end | runs | at most | `clean_runs` |
| `bad_proposals` | proposals declined or discarded | proposals | at most | `started_proposals` |
| `discarded_proposals` | proposals discarded | proposals | at most | `started_proposals` |
| `started_proposals` | proposals that became a run | proposals | at least | `bad_proposals` |

All of `dodaios/folio/` is on the kernel paths of the self-change registry
(`EVIDENCE_PATHS` in `dodaios/self_change/surfaces.py`), which records and
judges Folio's own work: Folio composes goals, never its yardstick, and no
change the assistant makes to itself can reach the registry (`metrics.py`),
the modules a goal is counted and judged through (`goals.py`: which runs and
proposals a goal counts, `measure`, `guard`, `met`; `record.py` and
`capability.py`: what a settled run, a run merged as built, a decided proposal
and a run at a level are; `store.py`: what a goal is judged against, and the
refusal to write a target again), or the modules that write the facts the
registry counts (`review.py`, `builder.py`, `supervisor.py` and `loop.py`: how
a run ended, whether the person changed it before the merge, the checks that
failed on its pull request and its follow-up orders). The registry counts with
the record's own definitions (`capability.clean`, `record.median`,
`record.nudges_of`, `record.UNWANTED`), so the page and a goal never count one
fact two ways.

**A goal is a bet.** From the moment it opens it also holds the four fields
below. They are written once. Neither they nor the target can be written
again: the store has one call that opens a goal and one that ends it, and
`folio.db` itself refuses an update of what a goal asked for or of a goal that
ended (two triggers on the `goals` table).

| Field | Holds |
| --- | --- |
| `trigger` | Why the goal was opened: `{"kind", "runs", "proposals"}`. `kind` is the observation (`below_top_level`, `unwanted_proposals`, `many_follow_ups`, or `composed` for a goal Folio composed); `runs` and `proposals` are the ids behind it: the runs the rule looked at, the proposals that were declined or discarded, or a composed goal's baseline. |
| `prediction` | What Folio expects the goal's metric to be over its window: `{"value", "span", "so_far", "too_few", "needed"}`, read as "expects `value` of `span`; so far here `so_far.value` of `so_far.counted`" ("expects 3 of 5; so far here 4 of 9"). It comes from counts only, no model: for a count, the share in the record so far applied to the window and rounded to a whole run or proposal; for a median (`median_nudges`, `median_settle_hours`), the median so far. The record is every counted run at that level, every decided proposal of that source, every settled run of the project, or, for a composed goal, everything its subject counts (the settled runs of its cell, source, folder, level or project, or the decided proposals of Folio's own sources there). With fewer than 3 (`needed`) in the record, `value` is `null` and `too_few` is true: too few to say. |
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
| `given_up` | the window can no longer be filled: the person switched the project off (`project_off`), the project is gone from the library (`project_gone`; in both cases the composed goals that wait for the seal are dropped with the open ones), the source is no longer one Folio answers for (`source_off`), or a composed goal's subject gets too little of the work (`subject_idle`: since it opened the project's own runs, or decided proposals, would have filled its window 40 times over, `IDLE_WINDOWS`, and its own window is still not full; with `project`, how many of those ended, and `counted`, how many the goal counted) | as named | no |
| `superseded` | another goal replaced it: the project fell below the level the goal counts, so the goal for the level it is at now took its place, or the open goal that already holds that subject and metric did (one bet, one goal); until one of them does, the old goal keeps its place | `level_fell`, with `by`: the id of the goal that took its place | no |

`given_up` and `superseded` leave no lesson: nothing was measured to the end.
A project that is only inactive for a while keeps its goals open; a composed
goal on a folder or cell the work has moved away from does not hold one of the
2 places for good.

What a goal is measured with is the registry (`metrics.py`); `goals.py` picks
what it counts (`measure`, `guard`), and both are kernel code. A goal names a
metric and nothing more; no field of a goal changes how the metric is counted.

#### Goals Folio composes

The fixed rules come first. After them, in the research slot of a project (the
same pass, after the charter), when a seat is free under the background policy,
one small model call may compose up to 2 goals as sentences of the grammar. The
call goes through the seat research uses: a subscription or a local model,
never a paid key. When no seat is free the call defers: nothing is composed,
nothing fails, and the next pass may try again. A project is asked at most once
a day (`COMPOSE_EVERY_MS`), only with 10 settled runs or more (`COMPOSE_FROM`),
and only while fewer than 2 goals are open or wait (`MAX_OPEN`); every open
goal counts, however long ago it opened. The model sees the registry, the
subjects, and the record in counts (the cells and sources, Folio's own only,
and the busiest folders); nothing about the assistant itself.
It is also told every subject and metric it may not take, each once, with
why: a goal on it is open, waits, was turned down by the person, or ended
within the last 14 days. That list is never cut: a bet left out is one the
model would compose again. The step reads and writes `folio.db`, and takes
the goal steps' lock (below), in a worker thread: the server's loop only waits
for the model's answer.

Python checks every sentence before it counts, and refuses it with a reason
code and the numbers behind it:

| Code | Refused when |
| --- | --- |
| `full` | 2 goals are already open or wait for the person |
| `subject_unknown` | the subject is not one of the grammar's, the project's record does not know which one it names, or it names a source or cell of the person's own ideas |
| `metric_unregistered` | the metric is not in the registry |
| `unit` | a folder subject with a metric that counts proposals |
| `direction` | the direction is not the registry's |
| `guardrail_unregistered` | a named guardrail is not a registered metric of the same unit, or is the goal's own metric |
| `window` | the window is below 3 or above 10 (`SPAN_MIN`, `SPAN_MAX`) |
| `too_few` | fewer than a window of runs or proposals has ended to count the baseline from |
| `already_met` | the baseline, the last window before now, already reaches the target |
| `out_of_reach` | the target lies further from the baseline than the band allows: for a count 2 of every 5 of the window (`BAND`), at least 1; for a median half the baseline rounded up (`MEDIAN_BAND`), at least 1. Whatever the band, no target is below 0 (no count and no median is) and a count target is never above the window: such a goal could never be met |
| `duplicate` | a goal with the same subject and metric is open or waits (`of`: `open`), ended less than 14 days ago (`DUPLICATE_MS`; `of`: its id, however long ago it opened), or the person turned it down with "Not this one" less than 14 days ago (`of`: `turned_down`) |

`already_met` and `out_of_reach` are the minimal criterion: a goal is worth
setting only if it is not already reached and not out of reach. A composed goal
that passes opens as a bet like any other, of the kind `composed`, with its
subject stored as `<subject>:<which one>` (`cell:scout/fix/1`, `project:`,
`folder:src/app/`), its prediction, its guardrails and its trigger
(`{"kind": "composed", ...}`). It is judged, ended and taught from exactly like
the fixed goals; a missed one leaves the lesson "Folio missed its own goal
composed for the cell 'scout/fix/1': clean_runs was 1 over 5 runs, the goal was
at least 4."

In mode 1 a composed goal waits for the person's seal instead, marked as
composed, with every guardrail it will be set with: the ones its metric
implies, then any the sentence named, so the person sees what the seal opens.
It waits 14 days at most (`WAIT_MS`) and, while it waits, takes one
of the 2 places, against the fixed rules too: they open nothing into a place a
waiting goal holds, nor on its subject and metric, so at most 2 goals are open
or wait at any time and the person's "Set this goal" never finds its place or
its bet taken. Setting it checks it again against the record as it is then; a
refusal leaves it waiting and says why. "Not this one" drops it and remembers
it for 14 days: until then the same subject and metric is a duplicate, and the
model is told the person turned it down, so it does not wait under "Needs you"
again the next day. A project switched off or gone drops what waits with its
open goals; that is not remembered as turned down. In modes 2 and 3 a composed
goal opens at once. The learning pass, the composing step and the person's
seal or discard run in different threads; each step on a project's goals
(`review`, `give_up`, `offer`, `seal`, `discard`) holds one lock per `folio.db`
from its first read to its last write, so two of them never take the same
place or write back a list of waiting goals the other has just changed.
`GET /api/folio` lists what waits as `waiting_goals`
(`[{"id", "project", "sentence", "at_ms"}]`, the sentence with all its
guardrails); every goal carries `metric` and the registry's `direction`. The
person sets one with `POST /api/folio/projects/{key}/goals/waiting/{id}/seal`
and turns one down with `POST .../discard`. Both need the person at the app's
window, as a charter does: turning a goal down keeps its bet from being made
for 14 days, so it chooses what Folio is measured on too. Both answer 409 with
the refusal's code. A goal that ended without counting anything (it gave up
before its window got a run) says "Nothing was counted before it ended."
rather than a count or a median of nothing.

`GET /api/folio` carries every goal with these fields next to the ones it had
(`trigger`, `prediction`, `parents`, `reason`, and `guardrails` as
`[{"metric", "baseline", "reading", "fell", "too_few"}]`, `reading` being the
metric over the window so far or at the end). A goal from a `folio.db` written
before this reads with the fields empty; the file is migrated in one step when
it is opened and loses nothing.

A goal changes nothing by itself. It is a measurement Folio commits to before
the runs happen.

### Which run starts next (`choice.py`)

What the person sealed always starts first. Among the proposals Folio may
start by itself, it prefers the kind of work it knows least about:

1. nothing from a rested source;
2. a mastered cell is skipped while any other choice exists;
3. the cell with the fewest settled runs first;
4. among equals, the cell whose outcome is the least certain: the share of
   clean merges nearest to one half;
5. then the order it always had: the project, the source, the oldest first.

The first line of every run's journal says why it was started ("Chosen
because no run of this kind of work has finished here yet.").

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

The choice of projects, the mode, a seal (of a proposal or of a goal Folio
composed), turning down a goal Folio composed, an approval and switching the
loop back on need the person at the app's window. An agent with the control key can
read the page, add an idea, ask for changes and pause the loop; it cannot
approve its own work.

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
  days, 4 of 5, the fixed goals' targets, the band and window a composed goal
  must keep to) are fixed in code; a composed goal chooses its target only
  within them. A missed goal leaves a lesson and nothing else.
- A goal's prediction is stored and shown, but not yet scored: nothing compares
  predictions with results over many goals.
- No setting switches a single source off. A `source` goal is given up when
  its project is switched off or its source leaves the list Folio answers for.
- A goal does not steer anything by itself. What acts on the record is the
  choice of the next run, the rest of a source, and the lessons a later
  coding agent and the idea step read. The scouts are plain Python and do not
  read lessons: a scout that proposes badly is rested, not improved.
- No proof of improvement beyond the counts shown. "Getting better" compares
  4 runs with the 4 before, in one cell; that is too few to rule out chance,
  and nothing is controlled for (harder proposals, another coding agent, a
  changed project).
- The choice of the next run is a fixed order, not a measured learning
  progress: it prefers what has few runs and an uncertain outcome. It does not
  yet prefer the cell where the record is improving fastest.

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
