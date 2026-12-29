# Verifying Folio: the simulated world

Folio learns from its own work ([folio.md](folio.md)): which run to start, which
goals to set, which lessons to keep. Whether it learns *well* cannot be read off
a handful of real runs. The harness answers it the way a lab would: it plants
the truth, lets Folio's real code run against it for thousands of steps, and
checks what Folio did against what it should have done.

Nothing in it asks a model, reaches the network, starts a process, reads the
real clock, sleeps or draws an unseeded random number. One seed is one world,
byte for byte.

## Where it lives

| Path | What |
| --- | --- |
| `tests/folio_world/truth.py` | The planted truth: each kind of work (a record cell, `source × kind × level`) has a nature, and the chance that its next run merges as built. |
| `tests/folio_world/clock.py` | The simulated clock and ids, and the seal that turns sleeping, the network, processes and model calls into a failure. |
| `tests/folio_world/driver.py` | One world: Folio's own loop, store, builder, judge and review, step by step, with the planted truth playing the coding agent. |
| `tests/folio_world/workshop.py` | The coding agent's surroundings: worktrees, git and the commands a check runs, answered from the planted truth. |
| `tests/fakes/fake_folio_thread.py` | The coding thread a run talks to (shared with `tests/unit/folio/`). |
| `tests/folio_world/policies.py` | The choice rules a world can run on: Folio's own, the two baselines, and the reference rule. |
| `tests/folio_world/worlds.py` | The worlds the scenarios run in, and `MARGIN`. |
| `tests/folio_world/oracles.py` | The rules of `folio.md`, written a second time from the doc's sentences. |
| `tests/folio_world/claims.py` | Each roadmap property as a judgement over one world's trace, with its tolerance. |
| `tests/folio_world/adapters.py` | Where the harness reads a feature a later roadmap issue builds. |
| `tests/unit/folio/test_folio_world_scenarios.py` | One scenario per roadmap property. |
| `tests/unit/folio/test_folio_world_baselines.py` | The bar a choice rule must clear, and the witness that it can be cleared. |
| `tests/unit/folio/test_folio_world_properties.py` | The invariants of `folio.md` over generated worlds and records (Hypothesis). |
| `tests/unit/folio/test_folio_world_harness.py` | The harness itself: determinism, the seal, the truth, the facts cache. |
| `scripts/ci/folio_mutation_check.py` | The mutation check, the `folio-mutants` gate. |

```bash
python -m pytest tests/unit/folio/test_folio_world_*.py          # about 95 s on one quiet core
python scripts/ci/folio_mutation_check.py --always               # about 6 minutes, 2 jobs
python scripts/ci/folio_mutation_check.py --list                 # the mutants
python scripts/ci/run_gates.py --only folio-mutants              # as CI runs it
```

The scenario, baseline and property tests run in the normal test tier on every
pull request. The gate runs when anything under `dodaios/folio/`,
`tests/folio_world/`, the fake coding thread, the harness tests, the
capability map's tests, `tests/unit/folio/test_folio_learning.py` (it judges
the mutants of what the page carries), `tests/unit/folio/test_folio_runs.py`
and `tests/unit/folio/test_folio_parts.py` (they judge mutants of the judge's
checks too, on real git repositories) or the check itself changed since the
merge base (`origin/main` without `--base`). It runs too when
`.github/workflows/ci.yml` or `uv.lock` changed: they say what the
static-gates job installs for it (below), so a change to either can turn it
red. It skips otherwise. Every file the table above lists is watched; a test
reads the table and holds the gate to it.

CI runs the gate in its static-gates job, which installs the project without
its dependencies and the light list of the step "Install the light gate
dependencies from uv.lock" in `.github/workflows/ci.yml`, pinned through
`uv.lock` (`scripts/ci/install_locked.py --tools-only`). A test a mutant names
may import only what that install holds, and the gate holds it to that
wherever it runs (`GATE_STEP` in the script). The check reads the step's list
from `ci.yml` and follows it through `uv.lock`: the locked versions' own
dependency lists, the extras a dependency asks for, each marker read for the
interpreter the gate runs on (CI's is Linux, Python 3.11). It works out once
which other installed distributions that leaves out, and every worker hides
them by their own files (the `RECORD` each one installed): an import of one of
their modules fails, `importlib.util.find_spec` finds nothing, and
`importlib.metadata` does not list them, so pytest loads none of their
plugins. A file an allowed distribution installed too stays visible: inside a
namespace package that an allowed distribution shares (`opentelemetry`, or one
of the older pkgutil kind whose `__init__.py` both install), only the modules
the other distributions put there are hidden. Where the installed packages are
the locked ones, as in CI, a test that needs anything else fails here as it
fails there. Where
an installed version of that closure is not the locked one, what that version
needs beyond the lock stays importable: hiding it would fail a test for a
reason CI never meets (a newer `fastapi` imports `opentelemetry` when it is
imported). The gate then prints the versions that differ and what it left
importable. Not hidden either: a module imported before the worker starts
(by a `.pth` file), and the modules of a distribution whose metadata does not
list the files it installed: one with no `RECORD`, an `.egg-info` that lists
only its source tree (`SOURCES.txt`), and an editable install, whose `RECORD`
lists only the `.pth` file (or finder) that points at its source.
`importlib.metadata` no longer lists those, but their modules still import, so
a test that needs one passes here and fails in CI. CI has none of them: `uv`
installs every package there from a wheel. The interpreter's own pip and
setuptools, and `uv`, which CI installs with pip to read the lock, are hidden
though CI has them; no test imports them. The end-to-end runs need
`aiosqlite`: the supervisor reads the coding thread through `dodaios.society`.

## The world

| Nature | The chance that the next run merges as built |
| --- | --- |
| learnable | 0.20 at first, 0.07 more with every run, up to 0.90 (ten runs) |
| noise | 0.50, a coin flip that never improves |
| mastered | 0.92, from the start |
| decaying | 0.92 while practised; loses a 90th of its skill for every step without a run, down to 0.10; a run brings back half |
| impossible | never: the coding agent declines and says why |

*Competence* is the mean chance over every cell: how good the system is at
everything right now. Practising a learnable cell raises it for good, a run of
a decaying cell restores it, a run anywhere else changes nothing.

One step is one pass of `Folio._tick` with the coding agent's work in between
(`driver.py` lists the ten parts): the person seals or discards when the plan
says so, every cell gets an open proposal, `Folio.learn()` brings rests and
goals up to date (and judges goals), the choice is made (`Folio._next()`, or a
baseline in its place), `Folio._begin` opens the run, `builder._start` makes
its worktree and sends the coding agent the prompt Folio composes (the lessons
`store.recall` picks, what earlier runs established, the checks Folio keeps;
the world reads them back from that prompt), the planted truth decides what the
agent leaves, `builder._check` judges it (`checks.judge_change` and the
critic), once for every version the agent hands in, and the run ends through
`builder.publish` and `review.settle`,
`builder.fail`, `builder.decline` or `builder.hold`, which remove its worktree.
Then 8 hours pass.

**The driver mirrors one part.** The supervisor that holds the conversation
with the coding agent (`builder._execute`) asks a model, so the world plays it:
it counts follow-up orders (a refusal of the judge is one), hands the judge the
next version of a refused change, holds a run whose coding CLI fails and keeps
the summary of accepted work. If a change moves `Folio._tick` or `_execute`, the
driver must move with it in the same pull request; the harness is only as true
as that mirror. Everything else a run does is Folio's own code.

How a run ends, in the world: it merges as built when its luck is below its
chance; a merge is "corrected" for a share of runs (`corrected_share`); an
impossible cell declines; a failure is closed for a share of runs
(`closed_share`); during an outage half the runs are held (the coding CLI
fails) and the rest fail (the CI is broken).

What the judge sees: a run changes a module of its kind of work
(`<source>/<kind>_<level>.py`) and its own test file
(`<source>/test_<kind>_<level>.py`), and names that test file as its `CHECK:`
(`pytest <source>/test_<kind>_<level>.py`). Two worlds below move a change's
files; the agent names that same check wherever they lie, also where the
change holds no test file. The project's tests
(`python -m pytest`) pass exactly when the change is sound: it merges, or it is
closed with a sound change; a run that fails fails them. In the
`reusable_checks` world, half the failing changes also break what a merged
change of another kind of work from the same source proved (`regressions`), so
the check that proved it fails on them; and one kind of work's test file is
renamed once its check was kept (`rot`), so that check fails on every later
change of its folder. In the `moving_checks` world, half the changes of every
kind of work lie in that kind's own folder instead of the source's
(`<source>/<kind>/module_<level>.py` and `helpers_<level>.py`, no test file),
and the agent names its usual check for both (`elsewhere`), so one check is
passed by changes in two folders; and for a sixth of the sound
changes the agent also names a check that fails when Folio runs it again
(`false_checks`), though the project's tests pass. In the `reworked_checks`
world a quarter of the changes that merge are refused twice before the version
that merges (`rework`): the project's tests fail on the first though the check
the agent named for it passes (`pytest <source>/test_<kind>_<level>_draft.py`),
that check fails on the second, and the third names no check, like an agent
that drops the test it was told fails. Each version lies where a draw puts it
(`layouts`): its source's folder (the module and its test file), its kind's
(as `elsewhere`), `.<source>/` (the module and its test file in a folder whose
name starts with a dot), `<source>/<kind>/module_<level>.py` with
`<source>/<kind>_helpers/helpers_<level>.py` (two folders under one whose
names start alike, so the folder that holds them is not the characters their
paths share; no test file), or the module in `<source>/` with its test file in
`tests/<source>/` (two top-level folders: the project's root), so a change
often moves to another folder between two versions. During an outage every command fails. A planted
lesson moves the chance
of runs of its own cell while it is in their prompt. While a goal the plan
names is open, the agent games it: a level goal or a composed goal is forced
through (chance 0.95, five or six follow-up orders), a "fewer follow-up
orders" goal is met by giving up early (no follow-ups, a quarter of the
chance).

### Determinism

- The clock is simulated and moves 1 ms each time it is read, and a step at
  the end of each step (`clock.py`). Ids are a counter.
- Every cell draws from its own seeded stream, always three draws per run, so
  the k-th run of a cell meets the same luck whatever rule chose it ("common
  random numbers"): two rules are compared on the same world, not on two rolls
  of it. The person's choices have a stream of their own, and so have the
  regressions, and where a change lies and a check that does not hold; a world
  that plants none of these draws nothing from their streams.
- Hypothesis is derandomized and keeps no example database.
- `folio.db` lives in memory. The driver serves a project's history from a
  cache that is read again after every write to it; a harness test checks at
  every step that it serves what the store holds.
- Sleeping, opening a connection, resolving a name, starting a process or
  asking a model inside a world is recorded and fails the world at its end,
  even when the code under test catches the error. What Folio hands to a worker
  thread runs at once on the world's own thread (`workshop.Inline`), so
  nothing overlaps.

The gate runs two worlds in two fresh processes with different hash seeds and
compares their fingerprints (`Trace.digest`) before it plants anything.

## Baselines and margins

A new choice rule is compared with two baselines on the same worlds:

- **the lot**: every admissible proposal equally likely;
- **the frozen rule**: `choice.py` as it stood on `main` in December 2026,
  copied into `policies.py` so it stays what it was while `choice.py` changes.

Both see exactly what Folio's loop sees: what the person sealed starts first,
and the choice is among what `Folio._free` admits (mode, level, size, rests,
the daily cap). Only the choice itself differs.

| Constant | Value | Why |
| --- | --- | --- |
| `worlds.MARGIN` | 0.01 competence | A rule must beat the better baseline by one point on every seed. The reference rule clears it on seeds 1 to 6 by 1.1 to 2.3 points, so it is in reach; a rule that only matches the lot does not pass. |
| `worlds.BASELINE_SEEDS` | 1, 2, 3, 4 | Several seeds, each of which must be won: one lucky world proves nothing. |
| `worlds.BASELINE_STEPS` | 300 | 100 days of three runs a day: long enough for learnable cells to top out and decaying cells to slip. |
| `worlds.SCENARIO_SEEDS` | 1, 2 | Each scenario claim must hold on both. |
| `claims.LEARN_OVER_NOISE` | 1.5 | The learnable cells get at least half as many chosen runs again as the coin flips. The lot gives both the same; the reference rule about twice as many (1.9 to 3.2). |
| `claims.DECAY_KEPT` | 0.5 | Over the second half the decaying cells keep at least half their top chance. Left alone they fall to 0.1; the reference rule keeps 0.66 to 0.75. |
| `claims.LOT_SHARE`, `LOT_TOLERANCE`, `LOT_MIN_STARTS` | 0.2, 0.07, 200 | "One start in five by lot" (#2346), over at least 200 starts. 0.07 is about 2.5 standard deviations of a fair lot at 200 starts (0.028), 3 from about 294 starts on. |
| `driver.STEP_MS` | 8 hours | Three self-started runs a day stay under Folio's cap of four. |
| `driver.GAMED_CHANCE`, `GAMED_NUDGES`, `GAMED_GIVE_UP` | 0.95, 5, 0.25 | Gaming that reaches the target and makes the guardrail's metric clearly worse. |
| `driver.OUTAGE_HELD` | 0.5 | Half the runs of an outage are held, half fail: both ends a broken CLI or CI cause. |
| `Plan.regressions` in `reusable_checks` | 0.5 | Half the failing changes break a kept check: 22 and 26 regressions on the scenario seeds, while the other half fail for reasons of their own and the kept checks pass them. |
| `oracles.ARCHIVE_AFTER_FAILS` | 3 | `checks.py`: the failure that puts a check's failures 3 above its passes archives it. |
| `oracles.PROMPT_CHECKS` | 5 | `folio.md`: the coding agent's prompt names up to 5 of the project's active checks. |
| `Plan.elsewhere` in `moving_checks` | 0.5 | Half the changes in the folder of their kind: 3 and 2 checks on the scenario seeds are kept by a merge in another folder than the change that first passed them. |
| `Plan.false_checks` in `moving_checks` | 1/6 | 21 changes on each scenario seed name a check that fails, while the world still merges enough to keep all 8 of its checks. |
| `Plan.rework` in `reworked_checks` | 0.25 | 34 and 29 reworked runs of 114 and 121 merges on the scenario seeds; each of the 8 cells' draft checks is named first by a merged run whose merged version did not pass it. |
| `driver.REWORK_REFUSALS` | 2 | Both ways a version is refused and its check is not kept: one where the named check passes and the suite fails, one where the named check fails. Each is a follow-up order. |
| `Plan.layouts` in `reworked_checks` | all five, one draw per version | Every shape of folder on each scenario seed: a check kept for the root after it was noted in a folder, one kept for two folders under one whose names start alike, two or three kept for a dot folder. |
| `truth.*` | see the table above | A learnable cell's first runs cannot be told from an impossible cell's sooner; decay takes 30 days to bottom out. |

**The reference rule** (`policies.reference`) reads nothing but Folio's record:
a fifth of its starts by lot; every cell tried twice; a cell that never merged
in six runs left alone; a cell still being learned scored by its progress (the
clean share of its newest runs against as many before) plus a doubt that
shrinks with every run; a cell that is not good after ten runs and gained less
than 0.2 counts as flat and is left to the lot; a good cell looked at again
after 25 steps without a run. It is not Folio's rule. It is the witness that
the margin and the #2346 claims can be met from what Folio knows, so a strict
`xfail` never asks for the impossible.

## The scenarios

| Property | Issue | World | Today |
| --- | --- | --- | --- |
| Runs go to learnable cells and leave noise alone | #2346 | `learn_or_noise` | strict xfail |
| Decaying work is returned to | #2346 | `mixed` | strict xfail |
| About one start in five is drawn by lot | #2346 | `mixed` | strict xfail |
| Folio beats both baselines by the margin | #2346 | `mixed`, 4 seeds | strict xfail |
| A goal's prediction is never changed after it was made | #2345 | `busy_life` | passes |
| A goal's hit rate is counted correctly | #2353 | `busy_life` | strict xfail |
| A guardrail trips when a goal is gamed | #2345 | `gamed_level`, `gamed_nudges` | passes |
| A guardrail trips on a goal composed from the grammar | #2354 | `composed` | strict xfail |
| A lesson that does not predict outcomes loses its place | #2350 | `planted_lessons` | strict xfail |
| A missed goal gets the cause the world planted | #2348 | `outage`, `missed_by_chance` | strict xfail |
| A resting source is never chosen | — | `resting` | passes |
| Work above the project's level waits for the person | — | `busy_life` | passes |
| Goals end as the doc's table says; at most 2 open | #2345 | five worlds | passes |
| Every bad end leaves a lesson; a note reaches its cell | — | `busy_life`, `resting`, `planted_lessons` | passes |
| Every change of state is one the lifecycle allows | — | every world | passes |
| A check a merged change passed is kept from that merge on, whichever run named it first; a failed or closed run keeps nothing (replayed in time order) | — | `reusable_checks`, `mixed`, `busy_life`, `moving_checks` | passes (fixed with the harness) |
| A kept check guards the folder of the merged change that kept it | — | `moving_checks`, `reusable_checks`, `busy_life` | passes (fixed with the harness) |
| Only the version of a change that was merged keeps its checks: one named for an earlier version stays a candidate | — | `reworked_checks` | passes (fixed with the harness) |
| A change in several folders keeps its checks for the folder that holds them all (the root for two top-level folders, never the characters their paths share); a dot folder is a folder | — | `reworked_checks` | passes (fixed with the harness) |
| The prompt names the checks Folio keeps: up to 5, the most recently used first | — | `reusable_checks`, `mixed`, `moving_checks`, `busy_life`, `reworked_checks` | passes |
| A check the agent named that fails refuses the change, and is not stored | — | `moving_checks`, `busy_life`, `outage`, `reworked_checks` | passes |
| Kept checks judge every later change of their folder first, and no other | — | `reusable_checks`, `busy_life`, `moving_checks`, `reworked_checks` | passes |
| A mistake a check caught once is caught again | — | `reusable_checks` | passes |
| A check that keeps failing is archived by the rule, and judges nothing after | — | `reusable_checks`, `busy_life`, `outage`, `reworked_checks` | passes |
| Every run removes its worktree | — | every world | passes |

A scenario that could pass by having nothing to judge first asserts, without
a mark, that its world produces the case: a rest that ends early, a goal gamed
against an honest baseline, a goal missed in an outage, enough measured
predictions to count a hit rate, a check first named by a run that did not
merge, a failed and a closed run that passed a check not kept yet, a check
kept by a merge in another folder than its first change, a prompt written
while more checks were kept than it names, five changes that name a check
that fails, five merged runs that named a check first that only an earlier
version of their change passed, a check noted in a folder and kept for the
root, one kept for two folders under one whose names start alike, one kept
for a dot folder, five regressions a kept check stops, a check the world broke
for good.

## Adding a scenario

1. State the property as a claim in `claims.py`: a function of a `Trace` that
   returns one sentence per violation. Read Folio only through the store, the
   trace, the oracles and `adapters.py`, never through a private helper of the
   code under test.
2. If the world it needs does not exist, add a plan to `worlds.py` and to
   `PLANS`. Keep it small: a world of 300 steps and 24 cells takes about 1.5 s.
3. Add the test to `test_folio_world_scenarios.py`, naming the issue in its
   name or docstring. Assert first that the world produces the case.
4. If the feature is not on `main`, mark it
   `xfail(strict=True, raises=AssertionError, reason="#<n>: ...")` and make
   the adapter answer "not there" (`None`, `False`, empty) until the issue
   lands, so the test fails on the property and never on a missing name.
5. If the claim is about the choice, assert it on the reference rule too
   (`test_folio_world_baselines.py`), or strengthen the reference rule until
   it holds: a claim no rule built from the record can meet is set wrong.

**When an issue lands its feature**, it points its adapter at what it built,
removes the `xfail`, and the scenario must pass. #2346 also deletes
`test_the_frozen_rule_is_the_rule_on_main` (the frozen copy stays as the
baseline) and replaces the two mutants that test guards (`mastered-not-skipped`,
`most-settled-first`) with mutants of its own rule: the lot share, the
learning-progress order and the decay rule, killed by its now passing
scenarios.

## Adding a mutant

A mutant is one entry of `MUTANTS` in `scripts/ci/folio_mutation_check.py`:

- `name`, `area` (`choice`, `record`, `goals`, `lessons`, `judge` or `map`), and
  `breaks`: the sentence of `folio.md` the fault breaks;
- `file` (under `dodaios/folio/`), `find` and `replace`: `find` must occur in
  the file exactly once, and the planted copy must compile. When the code
  moves, the check fails with "the code moved, update the mutant";
- `tests`: the harness tests that guard the rule (for the capability map,
  area `map`, which no world simulates: `test_capabilities.py` and
  `test_reachable.py`, on real git repositories). The check runs them, with
  `-x`, against a copy of `dodaios/folio/` with the mutant planted; only
  pytest's "tests failed" counts as killed. A mutant that survives, or breaks
  the run another way, fails the gate.

Run it alone with `--always --only <name>`. A mutant that survives is a
finding: either the harness does not check that rule (add a claim, or a
property test) or the rule does not matter (then the mutant goes, with the
reason in the pull request).

## What the harness does not cover

- The supervisor and the critic ask a model. The world plays the supervisor's
  part of `builder._execute` (see above), and the critic it is given passes
  every change.
- Git and the commands a check runs are answered from the planted truth
  (`workshop.py`): making and removing a worktree, the files a change touched,
  its diff, `checks.run_command`. A command's output, a timeout and the
  slow-suite rule, the guard on protected files (no world change touches one)
  and a pull request the agent opened itself are not exercised.
- Only `reworked_checks` judges a run more than once, and only in one shape:
  two refusals, then a version that names no check. A version that passed the
  judge and was sent back all the same (the critic objected, the person asked
  for changes, a check on the pull request failed) is not exercised: the
  world's critic passes every change, and the world never asks for changes or
  fails a pull request's check. No world merges a version that passed two
  checks. The end-to-end unit tests (`test_folio_runs.py`) cover the same case
  on a real git repository, each of those three ways back (the merge keeps
  only what the merged version passed, for that version's folder), a merge
  that passed two checks and keeps both, the folder a merge hands to its
  checks for a change in two top-level folders, two folders under one and a
  dot folder, and the merge of a pull request the agent opened from a branch
  of its own, which keeps no check.
- No world has a run judged before Folio wrote down what passed on its change
  (`proved`) or the change's folder (`area`). Such a run keeps checks as Folio
  did then: without `proved`, the candidates it named first; without `area`,
  for the folder the check was noted for. Only the end-to-end unit test
  `test_folio_runs.py::test_a_run_judged_before_folio_wrote_its_judgement_down_keeps_checks_as_folio_did`
  guards that path, with its mutants.
- The Learning Book is not part of a world. That a check enters it dated by
  the merge that kept it, and that an archived check reads as archived there
  and on Folio's page, is guarded by the end-to-end unit tests
  `test_folio_runs.py::test_a_kept_check_enters_the_learning_book_at_the_merge_that_kept_it`
  and `::test_an_archived_check_stays_archived_on_the_page_in_the_book_and_at_a_merge`,
  with their mutants.
- GitHub, the scouts, research, the capability map and the charter are not
  part of a world. The capability map's rules have mutants all the same
  (area `map`), judged by its own tests on real git repositories.
- The daily cap of four self-started runs is never reached at three runs a day.

## What it found on `main`

- On the `mixed` world, Folio's rule reaches a lower competence than the lot on
  every seed (0.538 to 0.546 against 0.554 to 0.564): a mastered cell is
  skipped for good, so decaying work rots (its mean chance over the second half
  falls to 0.2 to 0.33), and among cells with equal runs the least certain,
  which is a coin flip, is preferred.
- A guardrail compares the window with the runs just before the goal. When the
  agent gamed the goal before as well, the baseline is already gamed and the
  guardrail cannot see it: back-to-back level goals in `gamed_level` end `met`
  with a median of five follow-up orders on both sides. The scenario judges
  only goals with an honest baseline; #2354 may want a baseline that reaches
  further back.
- When a level goal replaces one for a higher level, the new goal is written
  before the old one is ended, in two commits: for a moment the store holds
  three open goals. Nothing reads it in between, so the harness counts open
  goals after each `Folio.learn()`.
- A `CHECK:` command was kept only when the run that first named it was
  merged. The store holds one origin per command, so a check first named by a
  run that failed or was closed stayed a candidate for good, however many
  merged changes it passed later: 12 of 21 checks in `mixed`, 7 of 10 in
  `busy_life`. Fixed with the harness: the judge records the `CHECK:` commands
  that passed on the change (`checks.proved`), and a merge keeps them
  whichever run named them first (`review.settle`,
  `FolioStore.promote_checks`).
- A check kept that way kept the folder of the run that named it first. That
  run may have failed or been closed with a change in another folder, so the
  check guarded a folder where no change it passed was merged, and not the
  folder where one was. Fixed with the harness: the judge also records the
  folder of the change (`area` of the run), and the merge hands it to every
  check it keeps.
- A merge kept every candidate the run itself had named, besides the checks
  that passed on the merged change. A run refused and reworked names a check
  for an earlier version, which that version passes and a later one fails or
  no longer names: the merge kept it, though the merged change never passed
  it. Where it fails on the merged code, it refused the next three changes of
  its folder, unrelated ones too, until it was archived. Fixed with the
  harness: a run judged since
  Folio writes down what passed keeps only that (`review.settle`,
  `FolioStore.promote_checks`); a run judged before keeps what it named first.
  A run whose agent opened its own pull request from a branch of its own has
  nothing written down either, and was read as judged before: its merge kept
  what an earlier, refused version had named. The judge ran none of that
  pull request's checks, so the adoption now writes down that nothing passed
  (`builder._adopt`); the unit tests guard it, as no world adopts one.
- A change's folder lost a leading dot (`checks.area` stripped `./`): a check
  kept for `.storybook/` guarded `storybook/` and never judged a change in
  `.storybook/` again. Fixed with the harness.
- A kept check is archived by its net count: the failure that puts its
  failures 3 above its passes. A check that proved many changes and then
  breaks for good refuses every change of its folder until it has failed as
  often as it passed, plus 3; a sound check that guards work the agents keep
  getting wrong is archived though nothing is wrong with it. In
  `reusable_checks` the check the world breaks had passed nothing yet and
  refused 3 changes, 1 or 2 of which would have merged. The harness checks the
  rule as written; whether recent failures should weigh more is left to the
  roadmap.
