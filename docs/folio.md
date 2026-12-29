# Ideas & Implementation

Ideas & Implementation (internally Folio) is where Dodaios looks after the person's coding projects on its own. It
reads the projects the person actively works on, proposes work, starts a
coding agent in the project, looks after that agent until the work is done,
checks the result and ends with a pull request or a merge. The person decides
per project how far it goes.

Code: `dodaios/folio/`. Routes: `dodaios/ui/web/folio_routes.py`
(`/api/folio`). The page is the sidebar section `folio`.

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
checked. The person's approval on the page merges it once its checks pass.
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
- Research has a second kind of investigation, the opportunity round: capabilities
  the project does not have yet, from outside its code ("Opportunities", below).
  It takes the slot of a discovery when one is due.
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
| `opportunities` | candidate capabilities of the opportunity rounds: source, move, job, evidence, and how each ended (refused with the limit or rule, duplicate of what, passed, chosen) (`opportunities.py` owns this table) |
| `investigations` | resumable questions, checked revisions, evidence, decisions and stage results |
| `proposals` | the proposed work with its prompt, hypothesis, measure and objection |
| `runs` | branch, thread, checks, critic verdict, pull request |
| `journal` | one dated line per step of a run |
| `checks` | reusable checks |
| `lessons` | what failed, declined, closed, rejected and corrected runs taught, what such a run still established, and what a missed goal says |
| `rests` | a source Folio starts nothing from for a while: since when, until when, the counts behind it |
| `goals` | the goals Folio set itself, open and ended: what each asks, why it was opened, what Folio expected, its guardrails, its result and the reason it ended |
| `bets` | feature bets: the case, the measure (fixed once the trial started), the stage, the removal prepared with the case, the person's decisions, and how the bet ended with its counts (`bets.py` owns this table) |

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
you* (work to review, proposals to approve), *Pull requests* (runs in work),
*Ideas* (research, proposals that wait for a coding agent), *History* and
*Learned* (goals, kinds of work, sources of proposals, cells of bets, lessons,
checks). A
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
Folio's note, the agent's reason when it declined, the pull request and the
thread link; no row leaves the page by itself. Wherever a run's thread opens,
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

**What your decisions on bets teach** is a row per cell of bets under
*Learned* (`views/folio/BetRecord.tsx`): "Bets from" its source, its move,
whether it rests, how many of its decided cases the person took ("1 of 4
taken"), or, with fewer than 3 decided, that there are too few cases to say
("2 of 3 decided"), and when the person last decided one of its cases. Its
detail has every count (cases, taken, turned down, taken further, kept,
removed, built on later) and, while it rests, since when and until when, and
why: the cases turned down, the newest first, each with the person's reason as
they typed it.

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
for a waiting amendment. The opportunity round reads it ("Opportunities",
below): it runs only for a project whose charter is in force, and checks every
candidate against its limits. Proposals from the other sources are not checked
against it.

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

## Opportunities (`opportunities.py`)

Every other source of proposals looks at what exists (issues, untested files,
TODO notes), and a model asked "what is missing here" returns variants of what
it reads. The opportunity round proposes capabilities the project does not have
yet, from four other inputs, and names one way of varying for every candidate.

**Sources**, one per candidate:

| Source | What it starts from | Its evidence |
| --- | --- | --- |
| `need` | what the person does again and again by hand or works around: their own coding threads in the project (Folio's own never count), the requests the self-build loop counted more than once, the open issues they wrote | only refs to those items: a candidate that cites anything else, a stranger's issue, the map or a public reading, or nothing, is refused (`need_not_person`) |
| `adjacent` | two capabilities on the map that together give a third | two different current entries of the map (`adjacent_no_pair`) |
| `outside` | public primary sources read through `sources.py` | a reading of this round that had text (`outside_no_source`) |
| `transfer` | how another field solves the same job | the field it borrows from (`transfer_no_field`) |

**Moves**, one per candidate: `combine`, `transfer`, `invert` (turn one of the
charter's principles around, named by number; never a hard limit, and a
principle the person also wrote as a limit cannot be inverted:
`invert_no_principle`, `invert_limit`), `remove` (what could go away),
`automate` (a job done by hand), `serve` (a new situation or audience).

**A round** is a few model calls (four for a round of 24 candidates against two
limits, when every answer is complete), and one more per case it drafts
(below), each under the background policy on the path research uses
(`investigate.answer`: a subscription or a local model, never a per-token key,
yielding to the person's own sessions):

1. One call writes many cheap candidates: at most 6 per source, 24 in all, each
   a job in at most 12 words and one or two sentences. It is shown the
   charter, the map's current jobs, the person's needs, the public readings,
   the jobs of the 40 newest earlier candidates (none left `unjudged`), and the
   6 newest cases the person said no to (at the case or at the prototype),
   numbered, each with its title, its problem and the person's reason in their
   own words. A candidate that resembles one of them says how it differs,
   naming its number (`differs`: the case and one sentence of at most 240
   characters). A source's entries beyond its 6 are left out. What cannot be
   read (no known source or move, no job or text) is counted, not stored.
2. Python checks the evidence rule of each source and move (above), then
   **what the person turned down**: a candidate whose job resembles one of
   those cases by words (at least 2 words in common and a Dice score of at
   least 0.4 over the words that can name a job, against the case's title or
   the job of the candidate it was drafted from, whichever is nearer) and does
   not say how it differs from that very case is refused (`reason.code`
   `turned_down`, with the case, its title and the person's reason). A
   sentence about another case does not count. Each case is measured on its
   own: which other cases the person turned down changes nothing about it. A
   reshaped candidate (step 3) is checked again.
3. **The charter.** A call judges the remaining candidates against every hard
   limit, at most 48 candidate-limit pairs to a call (24 candidates against two
   limits in one call, against six limits in three), each call with a budget
   sized to the verdicts it asks for (600 tokens and 60 per pair), so no answer
   is cut off. Python keeps a limit as passed only where the answer says, for
   that candidate and that limit, that it does not cross it, and nowhere says
   otherwise: a limit the answer anywhere says is crossed is crossed. A verdict
   left out, or anything but a plain `true` or `false`, is unanswered: it does
   not pass the limit, and it is not a crossing either. A candidate that
   crosses a limit is kept in the table as refused, with the limit named
   (`reason.limit`, all crossed in `reason.limits`, any left unanswered in
   `reason.unanswered`). A candidate the judgement left unanswered, and named
   no crossing for, is asked about once more; if it is still unanswered it is
   refused as `unjudged`, with the limits left unanswered and none named as
   crossed. An answer that says nothing plain at all (prose, cut off before its
   first verdict, numbers written as text) leaves every candidate it was asked
   about unanswered; when the answer asked once more cannot be read either,
   the round could not finish (below). One call reshapes the candidates
   refused for a named limit ("the same job without crossing this limit"), and
   the reshaped ones are judged again against every limit: a second refusal is
   final (`reason.final`). The reshaped candidate keeps its source, move and
   evidence and names the one it reshapes (`reshaped_from`). A charter without
   limits needs no judgement.
4. **Novelty**, in Python: the distance (1 minus the score) of the candidate's
   job to the nearest current capability of the map (`capabilities.nearest`) and
   to the nearest earlier candidate of the project, any round, any state but
   `unjudged` (no judgement could judge it, so it may come again), or a
   candidate that passed earlier in the same round (the same weighted measure
   over the candidates' jobs). Below 0.4 it is a duplicate, with what it
   restates. A stale entry is a capability the project lost and does not count.
5. **Chosen by the person's taste, and by lot.** At most 3 of what passes are
   `chosen`, no two from the same cell of bets (one source with one move) and
   none from a cell that rests (below; such a candidate stays `passed`, with
   `reason.code` `cell_rests` and since when and until when). Every third slot,
   counted over all the cases drafted for the project so far, goes to a cell
   drawn by lot among the open ones, each as likely, seeded with the project
   and the slot's place (the candidate is marked `detail.drawn`). Every other
   slot goes to the cell the person's decisions favour most (its taste, below);
   among equals the one with fewer decided cases, then the order of spread: a
   candidate whose source and move no candidate before it has, then one with a
   new source, then one with a new move; among equals the more distant. The
   rest stay `passed`, ranked in that order of spread.
6. **Cases.** The chosen are drafted into cases of feature bets, best first,
   while fewer than 3 cases wait for the person (`Opportunities.cases`, one
   model call each through `bets.draft`). A draft the checks refuse is logged
   and marked on its candidate (`detail.draft.refused`), and is not asked
   again.

The round is written to `folio.db` at once, at its end and before its cases are
drafted: a round that stops half way (no seat answered, the loop needed the
seat) leaves nothing. Nor does a proposal or a judgement that cannot be read
(not JSON, or cut off): it is not a round in which the model proposed nothing
or the judge refused everything, so nothing is counted and the week is not
used up. Drafting that stops half way keeps the round and the cases drafted so
far; a chosen candidate of the newest round with no case yet (drafting
stopped, or there was no room) is drafted on a later pass, before any new
round (`opportunities.undrafted`), under the same conditions as a round except
the 7 days and the complete map.

**When a round runs.** In the slot of a research pass, when no investigation
has a step to take, for a project whose charter is in force, whose capability
map is complete (no surface waits to be sorted, since novelty is measured
against it), with room in its build queue (fewer than 8 proposals waiting), a bets share
above 0 and fewer than 3 cases waiting, and with a model seat free; at most
once in 7 days per project. A round counts against the bets share
(`bets.note_discovery`). Otherwise nothing
runs, nothing is stored and nothing is logged as a failure; research goes on
with a discovery.

**A round that could not finish** (no seat answered half way, say a local
model that cannot write the proposal in time or a subscription at its limit,
or the proposal or the judgement could not be read) waits an hour before it
runs again; the wait doubles with every such round in a row, up to a day, and
a round that finishes ends the wait. Drafting the round's cases that no seat
answered waits the same way, and a drafting pass that finishes ends the wait
too. The passes in between go to discovery, so the large proposal call is not
repeated every pass and discovery is not starved. When no seat answered, the
loop is told as well: research backs off as for a discovery the seat did not
answer. A seat that was free and gave nothing counts as no seat answering even
while another seat is the person's (they code on their subscription while the
local model cannot finish): waiting for them would repeat, every pass, the call
the free seat could not answer. Only when the person's own sessions alone kept
every seat from answering (a seat theirs, or taken half way) does the loop wait
for them, as for any research step: a round not yet stored is still due, and
the cases a stored round still owes are drafted on a later pass.

**No private word in a public search.** The `outside` source reads one public
subject per round, a name of the fixed list in `sources.py`: one this project's
research chose before, else any, the one read longest ago first. The subject is
chosen in Python; no project name, path, thread or issue text is ever part of
it, and `sources.passages` refuses any other subject. The person's threads,
issues and counted requests reach only the model call.

`GET /api/folio` carries the newest round per project that is switched on, as
`opportunities`: `round` (its counts: `written`, and how each of them ended,
`refused`, `duplicate`, `passed`, `chosen`, which add up to `written`; `reshaped`,
`unreadable`, `calls`, `subject`, `at_ms`), `next_ms` (when the next may run,
also after a round that could not finish; 0 when it may run now and none ran
yet) and its candidates, the chosen first. Before the first round `round` is
`null`. There is no page for it yet.

Limits fixed in code (`opportunities.py`): 6 candidates per source and 24 per
round, 320 characters of text and 160 of job, 8 refs per candidate, 5,000
tokens for the proposal, 48 candidate-limit pairs per judgement call with 600
tokens and 60 per pair, a duplicate below a distance of 0.4, 3 chosen, one
slot in 3 by lot, a resemblance to a turned-down case from a score of 0.35,
240 characters per `differs` sentence, one round in 7 days, a round that could
not finish again after an hour, doubling up to a day, 20 need items of each
kind, 60 capabilities and 40 earlier jobs shown, 2,000 characters of a public
reading. None of them is a surface a learner can change
(`dodaios/self_change/surfaces.py`).

## Feature bets (`bets.py`)

A new capability reaches a project as a bet with a stated end, never as an
open-ended feature. A bet passes four stages, and the person decides at the
first two:

```
case ──(the person: go)──> prototype ──(the person: go)──> trial ──(used)──> kept
 │                            │                              │
 └─(the person: no)─> dropped └─(the person: stop)─> shelved └─(unused at its end)─> removing
                                                                                        │
                                kept <── restoring <──(the person: undo)── removed <────┘
```

**The case** is one page. It says the problem, for whom, why now, the smallest
proof, what would end the bet, what it costs to run (naming every service or
server it needs), what it adds to the product's surface, and what it replaces
or which existing place it moves into. It also says whether it adds a new
top-level place to the product (yes or no; a yes is marked on the bet), the
name of the switch its trial hides behind, and the measure of its trial. A
case that leaves any of them empty is refused with the first one it lacks
(`bet_case_replaces`, `bet_case_ends`, ...). The charter decides what a bet may
need, and its silence is no yes: a case that names a service needs a charter
in force (`bet_needs_charter`), a line of it outside the hard limits and the
"not" list that names the service (`bet_service_not_allowed`; the person allows
a service by naming it in a line of their charter), and no hard limit or "not"
line that names it (`bet_crosses_limit`). A case that waits may wait for its
charter, so only a limit that names its service refuses it; from the go at the
case on, the charter is asked again at every edit of the case and at the go
before the trial. Every bet carries its removal from the case on: the prompt of
the run that would take it out again.

**Nothing starts by itself.** A case queues no work, in any mode. The person's
go at the case queues the prototype; the person's go after seeing the
prototype queues the trial. Each is a sealed proposal of source `bet`, built by
Folio's ordinary runs; a bet's proposal that goes back to the list waits for
the person again, in every mode. The proposal and the bet are written in one
transaction: neither is stored without the other. A declined run does not
settle a bet's work: the person asked for it, and may ask again.

**The prototype** is one run on its own branch and is never merged: its run is
opened in mode 1 whatever the project's mode, and an approval of it is refused
(`bet_prototype_never_merges`). The person sees it in its pull request or, on a
project that is not on GitHub, on its local branch with the diff, as any other
run. When the person moves on to the trial or stops the bet, the prototype's
run ends as stopped (it counts neither for the level nor in the record), its
pull request is closed and its worktree removed, and its branch stays (the run
is stopped first, so a pass that looks at runs in review does not settle it as
closed and delete its branch). A shelved prototype keeps its branch name and
what it established; the next prototypes of the project are told what it
established, and its branch while git still finds it. A prototype the person
rejects in review, or whose run fails or is closed, loses its branch as any
such run does ("Reject this work? Its branch is deleted."); what it
established is still told. A prototype being built is stopped at its run
first (`bet_prototype_running`); one the person stopped and then discarded is
shelved. The review screen offers no merge for a prototype.

**The trial** builds the capability behind the switch, off by default for
everyone but the person, and merges like any other change of the project's
mode. Its measure is fixed from the person's go on: the case can still be
edited before, never after (`bet_measure_fixed`), and `folio.db` refuses a
change of it with a trigger. Its days count from the moment its change
merged: not from the go, not while it waits in review. A measure is one of two
kinds, counted by code, never by a model:

- `uses`: uses the person reports while the trial runs
  (`POST /api/folio/bets/{id}/uses`); a report outside the trial is refused;
- `references`: the lines that name the capability on the default branch,
  counted by `git grep`, beyond those that were there when the trial landed
  (the trial's own lines among them). On a project on GitHub the default
  branch is fetched first, so what was pushed since counts and the trial's own
  lines are in the first reading. Git is asked at most once an hour, and
  always at the trial's end; when it cannot say, nothing is concluded and the
  bet waits, asked again hourly.

Reached within its days, the bet is kept. Not reached when its days are over,
the removal prepared with the case is queued, sealed by the person's go
before the trial, with what the trial landed (branch, pull request, commits).
Once it merged, the bet ends as `removed`, with the counts: "reached 1 of 2
in 7 days". A removal that fails is queued again once, then waits for the
person; one the person rejects, closes or discards keeps the bet.

**Ending a trial.** The person can end a trial at any time (step `end`). One
that has not landed stops, as if it had never been built (`trial_stopped`);
while its run is built or waits in review, the person stops or rejects that run
first (`bet_trial_running`). One that landed has its prepared removal queued
now, with the use counted so far: the way out of a trial whose use git can no
longer read. A trial whose run the person stopped and whose work they then
discarded ends as never built (`trial_not_built`) and frees the project.

**Undo.** The person can take a removal back. Not started yet, it is
withdrawn and the bet is kept. In review, the person rejects it there and the
bet is kept. Merged (even before a pass has seen it), a restore run reverts
its commits; once that merged, the bet is kept again, and a restore that does
not land leaves it removed, to be asked again. A restore is refused while
another bet of the project is past its case. A bet that ended stays as it
ended (`folio.db` refuses anything else); only `removed` can move on, to
`restoring`.

**Guards against overload.** At most 3 cases wait per project
(`bet_too_many_cases`), and at most 1 bet per project is past its case
(`bet_one_at_a_time`): a second bet cannot get its prototype while another is
in prototype, trial, removal or restore.

**One writer at a time.** The person's steps and Folio's pass can touch a bet
at once. Every write names the version of the bet it read; a bet that changed
in between is not overwritten, and the pass reads it again next time
(`bet_moved`). A use the person reports while a pass reads the bet is kept.

**Shares of self-started work.** The person splits what Folio starts by itself,
per project, into upkeep, improvement (research's proposals) and bets; 70, 20
and 10 by default, whole numbers that make 100 (`PUT
/api/folio/projects/{key}/shares`). The next run Folio starts by itself comes
from the share furthest behind its part over the last 7 days (a tie goes to
upkeep, then improvement); a share with nothing to start yields its turn, and a
share of 0 starts nothing. Below 5
starts in the window, `GET /api/folio/projects/{key}/bets` says the shares
cannot be judged yet, with the starts so far of the 5 needed.
A discovery round for new capabilities (#2358) counts against the bets share:
one runs only while that share is behind its part, and with a bets share of 0
none runs (`bets.may_discover`). What the person
sealed, a bet's work included, is not self-started and is not counted.

Drafting a case from an opportunity (`bets.draft`) asks the model once, through
the background path research uses, and then applies the checks of a case a
person writes. The opportunity is noted on the bet, so it is drafted once. The
draft is shown the project's earlier bets, and a case may name up to 5 of them
it builds on (`builds_on`); only earlier bets of the same project are kept. Its
prototype's prompt then names their branches and what they established.

**The person's reasons.** A "no" at the case (`drop`) and a stop after the
prototype (`shelve`) take the person's reason, optional (`{"reason": "..."}`).
It is kept word for word in the bet's decision and its result: nothing is
trimmed or reworded, spaces only count as no reason, and one longer than 2,000
characters is refused (`bet_reason_too_long`), never cut.

### What the person's decisions teach (`record.py`)

A **cell of bets** is the source and the move of the opportunity a case was
drafted from; a case the person wrote came from none and counts in none. Per
cell the record counts, from `folio.db` alone, never by asking a model: the
cases shown, taken (the go at the case), turned down (a "no" at the case),
taken further (the go before the trial), kept, removed, and **fruitful**: a
prototype the person stopped that a later bet they took built on. A stepping
stone counts as what it was, never as a failure.

**Taste.** Its points are taken + taken further + fruitful + kept; a trial
removed for want of use earns its bet nothing, so its go and its further are
taken back. Its taste is (points + 1) / (decided cases + 1), the 1 standing
for an untried case. So a cell with few decided cases stands above one whose
cases were turned down or whose trials were removed, and below one whose bets
were kept. The ratio orders cells inside a round; the
page shows the counts, never the ratio. With fewer than 3 decided cases the
record says it has too few to say, with "x of 3".

**A cell rests** when its last 3 decided cases were all turned down: from the
third "no", for 28 days, no slot of a round goes to it, neither by taste nor by
lot. A kept bet of the cell is the newest word on it, as a merge is for a
source: only cases decided after the newest kept bet count. So a bet kept
after the "no"s ends the rest at once and it takes 3 new "no"s to rest the
cell again, while a bet kept before them stops nothing. Otherwise the rest
runs out by itself, and the same three cases never begin a second one.
Counted from the bets each time, so nothing about it is stored.

`GET /api/folio` carries it per project in `record[].bets`: `cells` (per cell
its counts, `decided`, `too_few`, `needed`, `at_ms`, and `rest`: `since_ms`,
`until_ms` and the cases turned down, each with its title and the person's
reason; `null` when it does not rest), `turned_down` (the 6 newest "no"s, with
the step and the reason) and `built_on` (per kept bet the earlier bets it built
on). The page shows the cells as rows under *Learned* (above).

Routes, all under `/api/folio`: `GET /projects/{key}/bets` (the bets, the
cases waiting "x of 3", the bets past their case "x of 1", and the shares with
their starts), `POST /projects/{key}/bets` (a new case), `PUT /bets/{id}` (the
case, before its trial), `POST /bets/{id}/{step}` with `step` one of
`prototype`, `trial`, `drop`, `shelve`, `end`, `restore` (`drop` and `shelve`
with an optional `{"reason": ...}`), `POST /bets/{id}/uses`, and
`PUT /projects/{key}/shares`. A refusal answers 409 with its code. A "no" at
the case and a stop at the prototype are read, checked and written under the
store's lock, as the go at the case and the go before the trial are: of two
decisions that cross, the second is refused (`bet_not_a_case`,
`bet_not_a_prototype`) and never overwrites the first.

Limits fixed in code (`bets.py`): 600 characters per field of the case, 120 per
title, 8 services, 5 earlier bets built on, 2,000 characters of a reason, trials
of 7 to 60 days, 2 tries of a removal, a fetch of 30 seconds at most. In
`record.py`: a cell rests after 3 cases in a row turned down, for 28 days; 3
decided cases before the record says anything; 6 "no"s shown to a round. In
`opportunities.py`: a candidate resembles a turned-down case with 2 words in
common and a Dice score of 0.4. None of them is a surface a learner can change
(`dodaios/self_change/surfaces.py`).

## Who may do what

The choice of projects, the mode, a seal, an approval and switching the loop
back on need the person at the app's window. An agent with the control key can
read the page, add an idea, ask for changes and pause the loop; it cannot
approve its own work.

A charter is the person's word about a project. Writing its lines, confirming
it and discarding what waits need the person at the app's window, like a seal.
An agent with the control key can read it and ask for a draft, which is in
force for nothing.

A feature bet's decisions are the person's: the go at the case and before the
trial, stopping or dropping a bet, taking a removal back, editing a case,
reporting a use and setting the shares need the person at the app's window. An
agent with the control key can read the bets and write a case, which starts
nothing.

## Not built yet

- Feature bets have no page yet (#2360): they are read and decided through
  the routes above. The record of bets per cell has its rows (above).
- Whether a candidate resembles a case the person turned down is measured by
  words, like novelty: the same idea in other words is not caught.

- Work across several repositories in one run (level 4 work is proposed, and
  always waits for the person).
- A second critic on another model than the one that wrote the change.
- Only the opportunity round is checked against the charter; proposals from
  the other sources are not. The charter's lines are not checked for
  instruction-like wording either; the person reads every line before it counts.
- Whether a candidate crosses a hard limit is a model's judgement; Python only
  refuses what the judgement does not clear. Novelty is measured by words, so a
  restatement in other words is not caught as a duplicate.
- There is no page for opportunities yet (#2360).
- Folio does not change its own rules. The thresholds above (3 in a row, 14
  days, 4 of 5, the goal targets) are fixed in code; a missed goal leaves a
  lesson and nothing else.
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
`map`) are judged by those two files. The opportunity round is tested on real
git repositories with the test world's GitHub and a scripted model and public
search (`test_opportunities.py`); its mutants (area `opportunities`) are judged
by that file. Feature bets are tested on `folio.db` and once end to end on a
project that is not on GitHub, from the case to the removal of an unused trial
and back (`test_bets.py`); their mutants (area `bets`) are judged by that file.
What the person's decisions teach is tested on `folio.db` and on a real round
with the scripted model (`test_taste.py`), and in the taste world of the
harness (`tests/folio_world/taste.py`): a planted preference is learned within
24 decisions, a coin-flip cell is not, one slot in three is drawn by lot, and
the cells a round rests are the ones the person's own decisions rest.
Its mutants (area `taste`) are judged by those.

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
