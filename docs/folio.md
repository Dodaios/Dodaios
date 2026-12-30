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

One SQLite file in the data directory; no embeddings, no vector index.

| Table | Holds |
| --- | --- |
| `projects` | the person's choice, the mode, the activity reading |
| `capabilities` | what the project can do today: a job, its area and the evidence, at a revision |
| `capability_surfaces` | the reachable surfaces already put to a model, so each is asked about once |
| `charters` | per project: the confirmed charter, what waits for the person, and what the last draft read (`charter.py` owns this table) |
| `investigations` | resumable questions, checked revisions, evidence, decisions and stage results |
| `proposals` | the proposed work with its prompt, hypothesis, measure and objection |
| `runs` | branch, thread, checks, critic verdict, pull request; `explored` when the run was drawn by lot |
| `journal` | one dated line per step of a run |
| `checks` | reusable checks |
| `merges` | every merge of a run's commit Folio settled: the run, the commit, when |
| `lessons` | what failed, declined, closed, rejected and corrected runs taught, what such a run still established, and what a missed goal says |
| `rests` | a source Folio starts nothing from for a while: since when, until when, the counts behind it |
| `goals` | the goals Folio set itself, open and ended: what each asks, why it was opened, what Folio expected, its guardrails, its result and the reason it ended |
| `worth` | the weekly question "was it worth it?": what was asked about, when, until when, and the answer and sentence if the person gave them (`worth.py` owns this table) |
| `decisions` | every run Folio chose by itself: what it could have chosen, everything the choice read then, why it chose, whether by lot, and how the run ended (`decisions.py` owns this table) |

**Reusable checks.** A `CHECK:` command that passed is stored as a candidate
with the folder its change lived in (the deepest folder that holds every
changed file, `.storybook/` as much as `src/`; the project's root when the
files lie in two top-level folders); <!-- rule: keeps.candidate-folder -->
one that failed is not stored. <!-- rule: keeps.failed-not-stored -->
A candidate judges no change. <!-- rule: keeps.candidate-judges-nothing -->
When a change it passed is merged, the check becomes active, whichever run
named it first, <!-- rule: keeps.whichever-run -->
for the folder that merged change lived in: every later change in that folder
is judged with it first. <!-- rule: keeps.merged-folder -->
What the judge passed belongs to the commit it judged (`proofs`: for every
commit it passed, its checks and its change's folder): a merge keeps a check
only when the commit it merged is the very commit the judge passed it on, <!-- rule: keeps.merged-commit-only -->
and then keeps every candidate that commit passed, <!-- rule: keeps.every-check -->
in any of its judgements. <!-- rule: keeps.any-judgement -->
Every merge is settled once, against the commit it merged, also one of a
commit the judge never passed, which keeps nothing; <!-- rule: keeps.settled-once -->
`review.settle_merge` is the one place a check is kept. <!-- rule: keeps.one-function -->
A run can be merged more than once: the person merges its pull request, or its
local branch, while a follow-up is being built, and the follow-up becomes a
change of its own, a second pull request or the branch that moved on past the
merged commit. Folio settles that merge when it hands the follow-up over on
GitHub (before it pushes it and opens its pull request), <!-- rule: keeps.meanwhile-on-github -->
at its next look at a local branch, <!-- rule: keeps.meanwhile-locally -->
or before it merges the follow-up's local branch on an approval; <!-- rule: keeps.meanwhile-approved -->
a merge no follow-up moved past ends the run at the next look, and is settled
then, as the run's last merge is when the run ends; a run's second merge during
a follow-up is settled against its own commit too. <!-- rule: keeps.every-merge-of-a-run -->
Each settled merge is written down (`merges`: the run and the commit) in the
transaction that keeps its checks, <!-- rule: keeps.one-transaction -->
so a merge seen again, by a later pass, after a restart or by a second process
over the same file, keeps nothing again. <!-- rule: keeps.seen-again -->
The merge that ends a run is settled in the transaction that also writes the
run down merged: when that fails (the disk is full), nothing of it is written,
the run stays in review and the next look settles it. <!-- rule: keeps.end-in-one-transaction -->
The rest of the run's end (its proposal, its lesson, the journal line, the
cleanup) follows while the run reads as merged and still landing; a process
that ends before that is through leaves it so, and the next pass ends it. <!-- rule: keeps.end-healed -->

How Folio tells that a commit of a run was merged: on GitHub only the pull
request says so, merged, at the commit it held when it was (its head); Folio
never reads a GitHub merge from the history of the branches, so a squash or a
rebase merge there is settled against the commit the pull request held. <!-- rule: keeps.github-from-the-pull-request -->
Of a local branch Folio checks each commit of the run at every look: every
commit the judge judged, passed or refused (`judgements`), the one it handed
over, and the branch's tip when it is that commit or came after it (a commit
of the person's own). <!-- rule: keeps.local-commits-of-the-run -->
Such a commit is merged when the default branch holds it, or holds its change
in another form: squashed (one commit of the default branch makes the change
the branch made up to it, since it forked or since an earlier merged commit of
the run) or rebased (each of the branch's own commits up to it has one there
with the same patch), told by patch identity as `git patch-id`
reads it (the diff without its line numbers and whitespace), against the
default branch's commits since the run's base. <!-- rule: keeps.local-squash-or-rebase -->
A commit of the default branch that the run's branch merged in is not a commit
of the run, <!-- rule: keeps.merged-in-not-the-runs -->
unless the branch's tip is that very commit: a branch moved forward to the
default branch, by a fast-forward, reads as a branch the person added that
commit to, as git cannot tell the two apart. A commit the default branch holds
only because it holds a later merged commit of the run (by ancestry, or both
rebased) came with that one: two merges between two looks are one to Folio (it
looks again as soon as a follow-up ends). <!-- rule: keeps.two-local-merges-are-one -->
The tip's merge ends the run; any other is settled while it waits. A change
that landed with another patch (a conflict resolved, a line edited on the way,
the lines around it changed since) is not seen as merged, and the run waits in
review until the person closes it. While neither the default branch nor the
run's branch moved since a look that decided every commit, Folio reads nothing
again.
When git cannot decide whether a commit was merged (the commit is gone from the
repository, a patch cannot be read, the default branch holds more than 1,000
commits since the run's base, or git fails), Folio makes no guess: the commit is
written down as undecided (the run's `undecided`, and the log) and no merge is
settled for it; when git cannot tell whether the default branch holds a commit
that exists, nothing of the run is settled at that look, and the next look asks
again. <!-- rule: keeps.undecided -->
A merged pull request of a branch of the same name that is older than the run
is not a merge of the run, <!-- rule: keeps.older-pull-request -->
and neither is a commit the default branch shares with the branch because it
was moved back. <!-- rule: keeps.moved-back -->
A later version that passed the judge and never reached the pull request (its
push was refused, or GitHub was not connected) takes nothing from the commit
that did. <!-- rule: keeps.unpublished-versions -->
The check is in effect from that merge on (`kept_ms`; the Learning Book dates
it then). <!-- rule: keeps.kept-ms -->
An archived check stays archived, even when a merged change passed its command
again. <!-- rule: keeps.archived-stays -->
Only the version that was merged counts: a check the run named for an earlier
version of its change, which that version passed and a later one failed or no
longer named, stays a candidate, whether the judge refused that version <!-- rule: keeps.earlier-version-refused -->
or it passed and the critic, the person or a check on the pull request sent it
back. <!-- rule: keeps.earlier-version-sent-back -->
A merge of any other commit keeps no check: a pull request the agent opened
from a branch of its own (the judge reads only its files and runs none of its
checks), <!-- rule: keeps.adopted -->
also when a later version the judge passed on Folio's branch never reached it; <!-- rule: keeps.adopted-follow-up -->
a commit somebody pushed to the pull request's branch after the judgement, on
which the judge ran no check (Folio reads only its files before it merges one in
mode 3); <!-- rule: keeps.pushed-after -->
a commit the person added to a local branch. <!-- rule: keeps.local-commit -->
The last two are merges the person changed first, not "as built" (see the
level). <!-- rule: keeps.corrected -->
A check that is active keeps that folder. <!-- rule: keeps.active-keeps-folder -->
The coding agent's prompt names up to 5 of the project's
active checks: those that judged a change most recently first, then those that
have not judged one yet, newest first. A stored command runs without a shell, only when it starts with
a known test or lint runner, asks it for a test, a lint, a type check or a
build, and holds no shell syntax. What a runner may be asked for is a list in
`checks.py`: an install, a publish, another program or an option that names one
is not on it, and neither is a path that leads out of the project; such a line
is skipped, and the run's notes say so. `uv run` gets a fresh environment from
the lock file, never the project's `.venv`, and `npx` uses only what the
project has, also with `-y`. A check that keeps failing is archived: the
failure that puts its failures 3 above its passes archives it.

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
A run judged before Folio wrote down what each commit passed (`proofs`) is
merged on the last judgement it wrote down (`review.settle_merge`), each merge
once. <!-- rule: keeps.older-last-judgement -->
One judged before Folio wrote down what passed on its change (`proved`) keeps
the checks it named first when it is merged, as Folio did then: which version
passed them cannot be told. <!-- rule: keeps.older-without-proved -->
One judged before Folio wrote down its change's folder (`area`) leaves the
folder each check it keeps was noted for. <!-- rule: keeps.older-without-area -->
One judged before Folio wrote down the commit its checks passed on
(`proved_on`) keeps none of them: whether that commit is the one that was
merged cannot be told, and a later merged change that passes a check keeps it. <!-- rule: keeps.older-without-commit -->
A check a merge kept before Folio wrote down when, in a file from before or by
an older version since, is dated when it was noted, the only time the file
holds for it; every open of the file dates such checks (`_date_kept_checks`), <!-- rule: keeps.undated-kept-checks -->
and the Learning Book reads a check without that date the same way. <!-- rule: keeps.book-reads-undated -->

#### Rules and their guards

| Rule | Test | Mutant |
| --- | --- | --- |
| `keeps.candidate-folder`: A passed `CHECK:` command is a candidate for the deepest folder of its change | `tests/unit/folio/test_folio_parts.py::test_the_area_of_a_change_is_the_deepest_folder_that_holds_all_its_files[changed8-.storybook/]` | `dot-folder-loses-its-dot` |
| `keeps.failed-not-stored`: A `CHECK:` command that failed is not stored | `tests/unit/folio/test_folio_world_scenarios.py::test_a_check_the_agent_named_that_fails_refuses_the_change` | `failed-named-check-stored` |
| `keeps.candidate-judges-nothing`: A candidate judges no change | `tests/unit/folio/test_folio_runs.py::test_a_check_named_for_an_earlier_version_is_not_kept_by_the_merge` | `candidate-judges-a-change` |
| `keeps.whichever-run`: A merge keeps a check whichever run named it first | `tests/unit/folio/test_folio_world_scenarios.py::test_a_check_a_merged_change_passed_is_kept` | `candidate-waits-for-its-first-run` |
| `keeps.merged-folder`: A kept check guards the folder of the merged change | `tests/unit/folio/test_folio_world_scenarios.py::test_a_kept_check_guards_the_folder_of_the_change_that_kept_it` | `kept-check-keeps-the-first-folder` |
| `keeps.merged-commit-only`: A merge keeps a check only when it merged the commit the judge passed it on | `tests/unit/folio/test_folio_runs.py::test_a_commit_pushed_after_the_judgement_keeps_no_check_at_its_merge` | `proof-of-another-commit-kept` |
| `keeps.every-check`: A merge keeps every check its commit passed | `tests/unit/folio/test_folio_runs.py::test_a_merge_keeps_every_check_its_merged_version_passed` | `merge-keeps-only-the-first-check` |
| `keeps.any-judgement`: A merge keeps what its commit passed in any of its judgements | `tests/unit/folio/test_folio_runs.py::test_a_merge_keeps_what_its_commit_passed_whatever_a_later_judgement_passed[it-changes-nothing]` | `proof-of-a-commit-judged-again-replaced` |
| `keeps.settled-once`: Every merge is settled once, one of an unjudged commit too | `tests/unit/folio/test_folio_merges.py::test_every_merge_is_settled_once_against_its_own_commit` | `unjudged-merge-meanwhile-not-written-down` |
| `keeps.one-function`: `review.settle_merge` is the one place a check is kept | `tests/unit/folio/test_folio_runs.py::test_mode_2_runs_by_itself_and_stops_at_an_open_pull_request` | `merge-settled-past-settle-merge` |
| `keeps.meanwhile-on-github`: A pull request merged during a follow-up is settled when the follow-up is handed over | `tests/unit/folio/test_folio_runs.py::test_a_merge_the_person_made_while_a_follow_up_was_built_keeps_what_its_commit_passed[on-github]` | `merge-meanwhile-on-github-not-settled` |
| `keeps.meanwhile-locally`: A local branch merged during a follow-up is settled at the next look | `tests/unit/folio/test_folio_runs.py::test_a_merge_the_person_made_while_a_follow_up_was_built_keeps_what_its_commit_passed[locally]` | `merge-meanwhile-locally-not-settled` |
| `keeps.meanwhile-approved`: Such a local merge is settled before Folio merges the follow-up on an approval | `tests/unit/folio/test_folio_runs.py::test_a_local_merge_made_while_a_follow_up_was_built_is_settled_when_it_is_approved` | `merge-meanwhile-left-at-a-local-merge` |
| `keeps.every-merge-of-a-run`: A run's second merge during a follow-up is settled against its own commit | `tests/unit/folio/test_folio_merges.py::test_every_merge_is_settled_once_against_its_own_commit` | `second-merge-meanwhile-not-settled` |
| `keeps.one-transaction`: A merge is written down in the transaction that keeps its checks | `tests/unit/folio/test_folio_parts.py::test_a_merge_whose_checks_could_not_be_kept_is_not_written_down` | `merge-written-down-before-its-checks-are-kept` |
| `keeps.seen-again`: A merge seen again keeps nothing again | `tests/unit/folio/test_folio_parts.py::test_a_merge_seen_again_is_settled_once` | `merge-settled-again` |
| `keeps.end-in-one-transaction`: The merge that ends a run is settled in the transaction that writes the run down merged | `tests/unit/folio/test_folio_runs.py::test_a_merge_whose_checks_could_not_be_kept_is_settled_at_the_next_look[locally]` | `run-written-merged-before-its-merge-is-settled` |
| `keeps.end-healed`: A merged run the process left before its end is ended at the next pass | `tests/unit/folio/test_folio_runs.py::test_a_merged_run_the_process_left_before_its_end_is_ended_at_the_next_pass` | `merged-run-left-landing` |
| `keeps.github-from-the-pull-request`: On GitHub the pull request says whether, and at which commit, it was merged | `tests/unit/folio/test_folio_runs.py::test_a_pull_request_the_person_changed_and_merged_on_github_keeps_no_check` | `merged-pull-request-read-as-seen` |
| `keeps.local-commits-of-the-run`: Every commit the judge judged is checked for a local merge | `tests/unit/folio/test_folio_runs.py::test_a_local_merge_made_while_a_follow_up_was_built_is_settled_whatever_it_did[the-agent-amends-its-commit]` | `rewritten-version-merge-missed` |
| `keeps.local-squash-or-rebase`: A local branch squashed or rebased into the default branch is merged | `tests/unit/folio/test_folio_runs.py::test_a_local_branch_squashed_or_rebased_into_the_default_branch_is_merged[squashed]` (and `[rebased]`) | `squash-merge-not-seen` (and `rebase-merge-not-seen`) |
| `keeps.merged-in-not-the-runs`: A commit of the default branch merged into the run's branch is not the run's | `tests/unit/folio/test_folio_runs.py::test_a_default_branch_the_agent_brought_in_is_not_read_as_a_merge` | `branch-commits-read-as-the-runs` |
| `keeps.two-local-merges-are-one`: A commit that came with a later merged one is not a merge of its own | `tests/unit/folio/test_folio_runs.py::test_a_local_branch_the_person_added_a_commit_to_keeps_no_check_at_its_merge` | `merge-that-came-with-another-settled` |
| `keeps.undecided`: A local merge git cannot decide is written down and settled for no commit | `tests/unit/folio/test_folio_runs.py::test_a_local_merge_git_cannot_decide_is_written_down_and_settles_nothing` | `undecided-merge-settled` (and `undecided-merge-not-written-down`) |
| `keeps.older-pull-request`: A merged pull request older than the run is not its merge | `tests/unit/folio/test_folio_runs.py::test_an_older_pull_request_of_the_branch_is_not_read_as_a_merge_of_the_run` | `older-pull-request-read-as-a-merge-of-the-run` |
| `keeps.moved-back`: A commit shared because the default branch moved back is not a merge | `tests/unit/folio/test_folio_runs.py::test_a_default_branch_moved_back_is_not_read_as_a_merge` | `moved-back-base-read-as-a-merge` |
| `keeps.unpublished-versions`: Later versions that never reached the pull request take nothing from its commit | `tests/unit/folio/test_folio_runs.py::test_follow_ups_that_never_reached_the_pull_request_leave_its_commit_its_checks[its-push-is-refused]` | `judge-keeps-only-the-newest-earlier-commit` |
| `keeps.kept-ms`: A kept check is in effect, and dated, from its merge | `tests/unit/folio/test_folio_runs.py::test_a_kept_check_enters_the_learning_book_at_the_merge_that_kept_it` | `kept-check-dated-when-noted` |
| `keeps.archived-stays`: An archived check stays archived at a merge | `tests/unit/folio/test_folio_parts.py::test_an_archived_check_stays_archived_when_a_merged_change_passes_it_again` | `archived-check-revived-by-a-merge` |
| `keeps.earlier-version-refused`: A check named for an earlier, refused version stays a candidate | `tests/unit/folio/test_folio_runs.py::test_a_check_named_for_an_earlier_version_is_not_kept_by_the_merge` | `check-kept-for-an-earlier-version` |
| `keeps.earlier-version-sent-back`: A check of an earlier version sent back after the judge stays a candidate | `tests/unit/folio/test_folio_runs.py::test_only_the_merged_version_counts_after_a_version_that_passed_the_judge[the-critic-objects]` | `proof-of-a-passed-version-kept` |
| `keeps.adopted`: The agent's own pull request keeps no check at its merge | `tests/unit/folio/test_folio_runs.py::test_a_pull_request_the_agent_opened_elsewhere_keeps_no_check_at_its_merge` | `adopted-pull-request-keeps-what-it-named` |
| `keeps.adopted-follow-up`: Nor when a later version passed on Folio's branch never reached it | `tests/unit/folio/test_folio_runs.py::test_a_check_passed_on_a_commit_the_adopted_pull_request_never_held_is_not_kept` | `proof-of-another-commit-kept` |
| `keeps.pushed-after`: A commit pushed after the judgement keeps no check | `tests/unit/folio/test_folio_runs.py::test_a_commit_pushed_after_the_judgement_keeps_no_check_at_its_merge` | `landed-pull-request-read-as-handed-over` |
| `keeps.local-commit`: A commit the person added to a local branch keeps no check | `tests/unit/folio/test_folio_runs.py::test_a_local_branch_the_person_added_a_commit_to_keeps_no_check_at_its_merge` | `merged-branch-read-as-handed-over` |
| `keeps.corrected`: Those merges are corrected, not as built | `tests/unit/folio/test_folio_runs.py::test_a_commit_pushed_after_the_judgement_keeps_no_check_at_its_merge` | `corrected-merge-read-as-built` |
| `keeps.active-keeps-folder`: An active check keeps its folder at a later merge | `tests/unit/folio/test_folio_parts.py::test_a_check_kept_by_a_later_merge_guards_the_folder_of_that_merge` | `active-check-moves-to-a-later-merge` |
| `keeps.older-last-judgement`: A run from before `proofs` is merged on its last judgement | `tests/unit/folio/test_folio_runs.py::test_a_run_judged_before_folio_wrote_its_judgement_down_keeps_checks_as_folio_did[the-whole-last-judgement]` | `unwritten-folder-dropped` |
| `keeps.older-without-proved`: One from before `proved` keeps what it named first | `tests/unit/folio/test_folio_runs.py::test_a_run_judged_before_folio_wrote_its_judgement_down_keeps_checks_as_folio_did[neither-what-passed-nor-its-folder]` | `unwritten-proof-keeps-nothing` |
| `keeps.older-without-area`: One from before `area` leaves the noted folder | `tests/unit/folio/test_folio_runs.py::test_a_run_judged_before_folio_wrote_its_judgement_down_keeps_checks_as_folio_did[what-passed-but-not-its-folder]` | `unwritten-folder-read-as-the-root` |
| `keeps.older-without-commit`: One from before `proved_on` keeps none | `tests/unit/folio/test_folio_runs.py::test_a_run_judged_before_folio_wrote_its_judgement_down_keeps_checks_as_folio_did[what-passed-but-not-on-which-commit]` | `proof-of-an-unwritten-commit-kept` |
| `keeps.undated-kept-checks`: A check kept without a date is dated when noted, at every open | `tests/unit/folio/test_folio_parts.py::test_a_check_kept_without_a_date_is_dated_at_the_next_open` | `kept-checks-dated-only-when-the-column-is-added` |
| `keeps.book-reads-undated`: The Learning Book dates such a check when it was noted; no mutant: the check plants only into `dodaios/folio/` | `tests/unit/learning_book/test_learning_book.py::test_a_folio_check_is_dated_by_the_merge_that_kept_it_or_else_when_it_was_noted` | none |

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
contract and stands last: those in use, then those that wait for a merge (a
candidate: a quiet icon of its own, "waits for a merge" instead of its tally,
since it judged no change yet, and in its detail no tally and no folder it
applies to), <!-- rule: record.candidate-waits -->
then the archived ones. <!-- rule: record.archived-shown -->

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

#### Rules and their guards

| Rule | Test | Mutant |
| --- | --- | --- |
| `record.candidate-waits`: The page shows a candidate as waiting for a merge, not in use | `tests/unit/folio/test_folio_runs.py::test_a_merged_run_keeps_its_check_for_the_next_change` | `candidate-shown-as-in-use` |
| `record.archived-shown`: The page shows an archived check as archived | `tests/unit/folio/test_folio_runs.py::test_an_archived_check_stays_archived_on_the_page_in_the_book_and_at_a_merge` | `archived-check-shown-waiting` |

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
  one was asked, answered or not. Two processes over the same file that ask at
  the same moment ask once: the question is written by one statement that asks
  only while none keeps it waiting, so the second asks nothing. Never while the
  switch is off. Never while a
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
on a simulated clock and a seed. One scenario per roadmap property, baselines a
new choice rule must beat, property tests for the rules of this page, and a
mutation check (`scripts/ci/folio_mutation_check.py`, the `folio-mutants` gate)
that plants faults in a copy of `dodaios/folio/` and fails unless the harness
catches each. How to add a scenario or a mutant, and why the margins are what
they are: [folio-verification.md](folio-verification.md).
