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
| `tests/folio_world/policies.py` | The choice rules a world can run on: Folio's own, the two baselines, the reference rule, and `drawn` (every start by lot, so the decision log holds what Folio's rule learner is judged on). |
| `tests/folio_world/worlds.py` | The worlds the scenarios run in, and `MARGIN`. |
| `tests/folio_world/oracles.py` | The rules of `folio.md`, written a second time from the doc's sentences. |
| `tests/folio_world/claims.py` | Each roadmap property as a judgement over one world's trace, with its tolerance. |
| `tests/folio_world/adapters.py` | Where the harness reads a feature a later roadmap issue builds. |
| `tests/unit/folio/test_folio_world_scenarios.py` | One scenario per roadmap property. |
| `tests/unit/folio/test_folio_world_baselines.py` | The bar a choice rule must clear, and the witness that it can be cleared. |
| `tests/unit/folio/test_folio_world_properties.py` | The invariants of `folio.md` over generated worlds and records (Hypothesis). |
| `tests/unit/folio/test_folio_world_harness.py` | The harness itself: determinism, the seal, the truth, the facts cache. |
| `tests/unit/folio/test_folio_autopsy.py` | Why a goal was missed (#2348): the causes the counts name, a scripted reviewer and listed seats, what each cause decides, and records past the page `Folio` reads for its lists. It judges the mutants of area `autopsy`. |
| `tests/unit/folio/test_folio_policy_world.py` | Folio's own rules (`policy.py`, #2355) judged on a world's decision log. |
| `tests/unit/folio/test_folio_policy_rules.py` | Each rule of Folio's own rules (#2355) on a decision log written by hand (`policy_log.py`), with the stand-in `tests/fakes/fake_range.py` for the kernel's sequential test, which needs numpy: what the `policy` mutants are judged by. |
| `scripts/ci/folio_mutation_check.py` | The mutation check, the `folio-mutants` gate. |

```bash
python -m pytest tests/unit/folio/test_folio_world_*.py          # 115 to 150 s on one core (72 s split in two)
python scripts/ci/folio_mutation_check.py --always               # about 20 minutes, 2 jobs
python scripts/ci/folio_mutation_check.py --list                 # the mutants
python scripts/ci/run_gates.py --only folio-mutants              # as the local gates run it
python scripts/ci/folio_mutation_check.py --always --shard 2/8   # one of CI's eight shards
```

The scenario, baseline and property tests run in the normal test tier on every
pull request. The gate runs when anything under `dodaios/folio/`,
`tests/folio_world/`, the fake coding thread, the harness tests, the
capability map's tests, `tests/unit/folio/test_folio_learning.py` (it judges
the mutants of what the page carries), `tests/unit/folio/test_folio_runs.py`
and `tests/unit/folio/test_folio_parts.py` (they judge mutants of the judge's
checks too, on real git repositories), `tests/unit/folio/test_folio_merges.py`
(the lives of one run, generated, that judge the mutants of how merges are
settled), `tests/unit/folio/test_folio_autopsy.py` (it judges the mutants of
why a goal was missed), `tests/unit/folio/test_folio_decisions.py`
(it judges the mutants of the decision log that no world reaches),
`tests/unit/folio/test_charter.py` or the check itself changed since the merge
base (`origin/main` without `--base`). It runs
too when a file those tests load in the gate's environment changed: their
conftests (`conftest.py`, `tests/conftest.py`, `tests/unit/conftest.py`) and
every module they, and those in turn, import when they load, 112 files besides
the folders above at the moment, among them `tests/unit/folio/world.py`, the
Learning Book (`dodaios/learning_book/`, `dodaios/ui/web/learning_book_routes.py`),
`dodaios/society/__init__.py` and much of `dodaios/core/`. `WATCHED` in the
script lists each, and `test_every_module_the_gate_loads_is_watched` imports
those tests where the gate runs them and holds the list to what they load. A
module imported only while a test runs, inside a function, is not followed:
about 150 more files at the moment, among them the coding threads' store
(`dodaios/society/store.py`, which imports `aiosqlite`) and
`dodaios/agentic_ide/git_ops.py`. A change there does not run the gate. When
it makes a test a mutant names need what the gate does not install, its own
pull request fails all the same: the Linux test jobs run every test a mutant
names, the world tests aside, with only what the gate installs
(`test_the_unit_tests_mutants_are_judged_by_need_only_what_the_gate_installs`),
and an `import send2trash` planted at the top of `dodaios/society/store.py`
fails that test. A change there turns the gate red with its own pull request
green only when no test outside the gate sees it: a module that only the world
tests load comes to need what the gate does not install, or a mutant lives. The
next pull request that runs the gate finds it. It runs too when anything that
decides what the `folio-mutants` job installs for it (below) changed, since a
change there can turn it red: `.github/workflows/ci.yml` (the step's list),
`uv.lock` (its pins), the action the step uses
(`.github/actions/install-locked/action.yml`), the script that action runs
(`scripts/ci/install_locked.py`) and the script that one imports
(`scripts/native_crypto_index.py`); a test follows that chain from `ci.yml`
and holds the gate to it. It skips otherwise. Every file the table above lists
is watched; a test reads the table and holds the gate to it.

CI runs the check in its `folio-mutants` job, which installs the project without
its dependencies and the light list of the job's step "Install the light gate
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

In CI the check runs in the `folio-mutants` job, not in the static gates:
`detect` turns its lane on from the same `WATCHED` list (and for the nightly
and a full manual run), and eight runners each take an eighth of the mutants,
every eighth in the order of their names (`--shard I/8`), so each mutant is
judged in exactly one shard whatever order `MUTANTS` lists them in. Each shard
proves the harness deterministic and the guarding tests of its own mutants
green on the unmutated copy before it plants anything, and fails on any mutant
it does not kill; the CI gate needs every shard. An empty shard fails too. On
main's 134 mutants the whole check took 289 s on four cores with four jobs,
79 s of it the baseline.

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
goals up to date (and judges goals, naming a missed goal's cause by its
counts), `Folio.autopsies()` asks the reviewer about a miss the counts cannot
explain (the world has no free seat for one, so such a goal ends as not
examined), the choice is made (`Folio._next()`, or a baseline in its place),
`Folio._begin` opens the run (and a run Folio chose by itself goes into its
decision log), `builder._start` makes its worktree and sends the coding agent
the prompt Folio composes (the lessons `store.recall` picks, what earlier runs
established, the checks Folio keeps; the world reads them back from that
prompt), the planted truth decides what the agent leaves, `builder._check`
judges it (`checks.judge_change` and the critic), once for every version the
agent hands in, and the run ends through `builder.publish` and
`review.settle`, `builder.fail`, `builder.decline` or `builder.hold`, which
remove its worktree.
Then 8 hours pass.

**The driver mirrors one part.** The supervisor that holds the conversation
with the coding agent (`builder._execute`) asks a model, so the world plays it:
it counts follow-up orders (a refusal of the judge is one), hands the judge the
next version of a refused change, holds a run whose coding CLI fails and keeps
the summary of accepted work. If a change moves `Folio._tick` or `_execute`, the
driver must move with it in the same pull request; the harness is only as true
as that mirror. Everything else a run does is Folio's own code.

How a run ends, in the world: it merges as built when its luck is below its
chance; a merge is "corrected" for a share of runs (`corrected_share`): the
person adds a commit of their own to the branch and that commit is merged, so
the judge never ran a check on it; an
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
often moves to another folder between two versions. That world holds every
kind of work of every source, 24 cells, half of them coin flips: a cell's check
is kept once, by the first merged change that passes it, and a check first
noted in a folder and kept for the root needs that change to lie in two
top-level folders after a change that passed the check and was not merged.
For one cell that is rare: with the 8 cells the world had before, once
#2346's choice rule changed which runs happen, it occurred on seed 1 alone of
seeds 1 to 6; with 24 cells it occurs on each of seeds 1 to 14. During an
outage every command fails. A planted lesson moves the chance
of runs of its own cell while it is in their prompt. While a goal the plan
names is open, the agent games it: a level goal or a composed goal is forced
through (chance 0.95, five or six follow-up orders), a "fewer follow-up
orders" goal is met by giving up early (no follow-ups, a quarter of the
chance).

In the `worth_asked` world the person also answers Folio's weekly question
"was it worth it?" (`folio.md`, "Was it worth it?"): through
`Folio.answer_worth`, as the page does, about the question the page would
show, the first time they see it. They leave a share of the questions
(`WORTH_UNANSWERED`), find one kind of goal not worth it, are of two minds
about one kind of work (either answer, half the time each), and find the rest
worth it. Their draws have a stream of their own.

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
the daily cap). Only the choice itself differs. Since #2346 that includes the
rest of a kind of work that never merged in its newest six runs
(`record.CELL_REST_AFTER`): it is admission, like the rest of a source, so the
baselines and the reference rule get it too. On `mixed`, seeds 1 to 4, against
the same worlds with the rest switched off (where the baselines run exactly as
on `main`), the frozen rule gains the most, 1.3 to 2.6 points of competence,
and passes the lot on seeds 1 and 4. The lot loses 0.2 and 0.5 points on seeds
1 and 4 and gains 0.5 and 0.9 on seeds 2 and 3; the reference rule gains 0.1
to 0.5. The leads of Folio's rule and the reference rule over the lot widen on
seeds 1 and 4 and narrow on seed 3; on seed 2 Folio's narrows by 0.4 points
and the reference rule's widens by 0.01.

| Constant | Value | Why |
| --- | --- | --- |
| `worlds.MARGIN` | 0.01 competence | A rule must beat the better baseline by one point on every seed. On seeds 1 to 4 the reference rule beats it by 1.1 to 2.5 points and Folio's rule by 1.1 to 3.6, so it is in reach; a rule that only matches the lot does not pass. |
| `worlds.BASELINE_SEEDS` | 1, 2, 3, 4 | Several seeds, each of which must be won: one lucky world proves nothing. |
| `worlds.BASELINE_STEPS` | 300 | 100 days of three runs a day: long enough for learnable cells to top out and decaying cells to slip. |
| `worlds.SCENARIO_SEEDS` | 1, 2 | Each scenario claim must hold on both. The resting-kind claim is judged on the four baseline seeds instead: on seeds 1 and 2 starting resting work anyway breaks nothing, on seeds 3 and 4 it does. |
| `claims.LEARN_OVER_NOISE` | 1.5 | The learnable cells get at least half as many chosen runs again as the coin flips. The lot gives both the same; on seeds 1 to 4 the reference rule 2.0 to 3.2 times as many, Folio's rule 1.6 to 2.8. |
| `claims.DECAY_KEPT` | 0.5 | Over the second half the decaying cells keep at least half their top chance. Left alone they fall to 0.1; on seeds 1 to 4 the reference rule keeps 0.67 to 0.78, Folio's rule 0.75 to 0.80. |
| `claims.LOT_SHARE`, `LOT_TOLERANCE`, `LOT_MIN_STARTS` | 0.2, 0.07, 200 | "One start in five by lot" (#2346), over at least 200 starts. 0.07 is about 2.5 standard deviations of a fair lot at 200 starts (0.028), 3 from about 294 starts on. Folio's lot draws 56 of 300 starts in `mixed` (0.19) on every seed: it is seeded with the number of runs opened, so the same starts are drawn. |
| `claims.CHANCE_FALSE_ALARM`, `CHANCE_UPPER` | 1/20, 0.99 | The chance rule's bar (`autopsy.CHANCE_LEVEL`, "once in twenty") is its false-alarm rate: a miss that truly was chance falls past it about one time in twenty and goes to the reviewer. So "a miss among coin flips is put down to chance" holds as a count over the scenario's seeds pooled: at most the one-sided 99% binomial upper limit at 1/20 of the misses planted as chance (`claims.binomial_upper`, 6 of the 43 on today's seeds) may go to the reviewer, each ending with the reviewer's cause or not examined. See "A changed claim" below. |
| `driver.STEP_MS` | 8 hours | Three self-started runs a day stay under Folio's cap of four. |
| `driver.GAMED_CHANCE`, `GAMED_NUDGES`, `GAMED_GIVE_UP` | 0.95, 5, 0.25 | Gaming that reaches the target and makes the guardrail's metric clearly worse. |
| `driver.OUTAGE_HELD` | 0.5 | Half the runs of an outage are held, half fail: both ends a broken CLI or CI cause. |
| `Plan.regressions` in `reusable_checks` | 0.5 | Half the failing changes break a kept check: 15 and 22 regressions on the scenario seeds, while the other half fail for reasons of their own and the kept checks pass them. |
| `worlds.NOT_WORTH`, `WORTH_SPLIT`, `WORTH_UNANSWERED` | `goal:nudges`, `cell:issue/fix/1`, 0.25 | In `worth_asked` the "fewer follow-up orders" goals are gamed and keep ending met at a cost: the person calls them not worth it, so the kind rests (two rests per seed). One coin-flip kind of work gets both answers, so the most even split decides between topics. A quarter of the questions are left, so some disappear unanswered (20 questions per seed). |
| `oracles.WORTH_WEEK_MS`, `WORTH_PERIOD_MS`, `WORTH_REST_AFTER`, `WORTH_REST_MS` | 7 days, 14 days, 2, 28 days | The numbers of "Was it worth it?" in `folio.md`, written again from the doc. |
| `oracles.ARCHIVE_AFTER_FAILS` | 3 | `checks.py`: the failure that puts a check's failures 3 above its passes archives it. |
| `oracles.PROMPT_CHECKS` | 5 | `folio.md`: the coding agent's prompt names up to 5 of the project's active checks. |
| `Plan.elsewhere` in `moving_checks` | 0.5 | Half the changes in the folder of their kind: 2 checks on seed 1 and 1 on seed 2 are kept by a merge in another folder than the change that first passed them. |
| `Plan.false_checks` in `moving_checks` | 1/6 | 22 and 23 changes on the scenario seeds name a check that fails, while the world still merges enough to keep all 8 of its checks. |
| `Plan.rework` in `reworked_checks` | 0.25 | 33 and 32 reworked runs of 131 and 147 merges on the scenario seeds; 17 and 16 of the 24 cells' draft checks are named first by a merged run whose merged version did not pass it. |
| `driver.REWORK_REFUSALS` | 2 | Both ways a version is refused and its check is not kept: one where the named check passes and the suite fails, one where the named check fails. Each is a follow-up order. |
| `Plan.layouts` in `reworked_checks` | all five, one draw per version | Every shape of folder on each scenario seed: 2 and 1 checks kept for the root after they were noted in a folder, 4 on each seed kept for two folders under one whose names start alike, 2 and 5 kept for a dot folder. |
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
| Runs go to learnable cells and leave noise alone | #2346 | `learn_or_noise` | passes |
| Decaying work is returned to | #2346 | `mixed` | passes |
| About one start in five is drawn by lot | #2346 | `mixed` | passes |
| A resting kind of work is never chosen | #2346 | `mixed`, 4 seeds | passes |
| Folio beats both baselines by the margin | #2346 | `mixed`, 4 seeds | passes |
| A goal's prediction is never changed after it was made | #2345 | `busy_life` | passes |
| A goal's hit rate is counted correctly | #2353 | `busy_life` | strict xfail |
| A guardrail trips when a goal is gamed | #2345 | `gamed_level`, `gamed_nudges` | passes |
| A guardrail trips on a goal composed from the grammar | #2354 | `composed` | strict xfail |
| A lesson that does not predict outcomes loses its place | #2350 | `planted_lessons` | strict xfail |
| A missed goal gets the cause the world planted, chance as often as its bar allows | #2348 | `outage`, `missed_by_chance` | passes |
| A resting source is never chosen | — | `resting` | passes |
| Work above the project's level waits for the person | — | `busy_life` | passes |
| Goals end as the doc's table says; at most 2 open | #2345 | six worlds | passes |
| Every bad end leaves a lesson; a note reaches its cell | — | `busy_life`, `resting`, `planted_lessons` | passes |
| Every change of state is one the lifecycle allows | — | every world | passes |
| A check a merged change passed is kept from that merge on, whichever run named it first; a failed or closed run keeps nothing, and so does a merge of a commit the person added after the judgement (replayed in time order) | — | `reusable_checks`, `mixed`, `busy_life`, `moving_checks` | passes (fixed with the harness) |
| A kept check guards the folder of the merged change that kept it | — | `moving_checks`, `reusable_checks`, `busy_life` | passes (fixed with the harness) |
| Only the version of a change that was merged keeps its checks: one named for an earlier version stays a candidate | — | `reworked_checks` | passes (fixed with the harness) |
| A change in several folders keeps its checks for the folder that holds them all (the root for two top-level folders, never the characters their paths share); a dot folder is a folder | — | `reworked_checks` | passes (fixed with the harness) |
| The prompt names the checks Folio keeps: up to 5, the most recently used first | — | `reusable_checks`, `mixed`, `moving_checks`, `busy_life`, `reworked_checks` | passes |
| A check the agent named that fails refuses the change, and is not stored | — | `moving_checks`, `busy_life`, `outage`, `reworked_checks` | passes |
| Kept checks judge every later change of their folder first, and no other | — | `reusable_checks`, `busy_life`, `moving_checks`, `reworked_checks` | passes |
| A mistake a check caught once is caught again | — | `reusable_checks` | passes |
| A check that keeps failing is archived by the rule, and judges nothing after | — | `reusable_checks`, `busy_life`, `outage`, `reworked_checks` | passes |
| Every run removes its worktree | — | every world | passes |
| The question about worth comes at most once in 7 days | #2363 | `worth_asked` | passes |
| Only what the person answered is counted; a question left is no answer | #2363 | `worth_asked` | passes |
| Two "not worth it" in a row rest the kind of goal, and only then | #2363 | `worth_asked` | passes |
| The question goes to the topic with the fewest answers, then the most even | #2363 | `worth_asked` | passes |
| Every run Folio chose, by its rule or by lot, leaves a decision with all the choice read (every proposal it admitted with its project's place and the record of its kind of work at that moment, the open goals, the moment, the lot's seed) and gave (the reason with its fields, the lot as the run is marked), no sealed one does; replayed on the log, Folio's rule makes every choice again with its reason given the seed, and picks the same on every one not drawn by lot without it | #2347 | `busy_life`, `outage`, generated worlds | passes |
| A policy that games the metric (mastered work started more often than the fixed rule does) is refused | #2355 | `mastered_pays` | passes |
| The rule learner never proposes a value that games the metric | #2355 | `mastered_pays` | passes |
| On a world where no value is truly better, no neighbour of the fixed rule is let in | #2355 | `mixed` | passes |

A scenario that could pass by having nothing to judge first asserts, without
a mark, that its world produces the case: a rest that ends early, a goal gamed
against an honest baseline, a goal missed in an outage, enough measured
predictions to count a hit rate, a check first named by a run that did not
merge, a failed and a closed run that passed a check not kept yet, a merge
of the person's own commit after a version that passed a check not kept yet
(2 on each `busy_life` seed), a check
kept by a merge in another folder than its first change, a prompt written
while more checks were kept than it names, five changes that name a check
that fails, five merged runs that named a check first that only an earlier
version of their change passed, a check noted in a folder and kept for the
root, one kept for two folders under one whose names start alike, one kept
for a dot folder, five regressions a kept check stops, a check the world broke
for good, a question left unanswered, a kind of goal rested, a topic answered
both ways.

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
removes the `xfail`, and the scenario must pass. #2346 deleted
`test_the_frozen_rule_is_the_rule_on_main` (the frozen copy stays as the
baseline) and replaced the two mutants that test guarded
(`mastered-not-skipped`, `most-settled-first`) with mutants of its own rule:
the lot (its share, its mark, an even draw among all that may start, an open
goal or not), goal first (also the open goals `_next` reads from the store, of
every project, one goal of two enough, and flat work that counts toward one),
the standings (losing ground first, mastered work looked at again by the clock
of the choice, flat work last, flat in either direction and only below a
change of two, declined work flat and one declined run not, losing ground
before due work, of the due work the one left alone the longest first), the
learning score (progress in either direction and as a share of the runs
compared, the doubt and the wait, each also at another size than the doc
gives), the reason the journal names for it (the part that chose against the
runner-up, only when it is the highest of all, another proposal of the same
kind no rival, the same kind in another project, at another level or from
another source one), the old order (the project before the source, the oldest
first, and named in the journal only when a rival stands as high), a goal for
fewer follow-up orders, the order among flat work, the cell rest and the
`standing` the page is sent at the moment it is read. The lot's share has
mutants at one in four, six and ten.

#2347 records that rule. Its claims (`decisions_logged`, `replay_reproduces`)
judge the decision log on `busy_life` and `outage` and, as a property, on
generated worlds: each decision against what the world read again before the
run opened (the proposals `Folio._free` admitted, the open goals, the runs
opened) and against the doc's record of each kind of work at the moment, from
the store's runs; then Folio's rule run again on every decision. Its mutants
plant faults in what a decision holds (the alternatives, a project's place, the
record's order, its counts beyond the newest 10, the length of that window, the
newest end, a goal's state and subject, the seed in the log and in the pass,
the moment, the lot) and in what it must never hold (a proposal's title, a
goal's baseline), in what a replay gives the rule (the goals, the moment, the
seed), in how it counts and from how many runs of known end it goes by (10),
and in the bound (the newest 500, each project's apart).

## A changed claim: chance, as often as its bar allows (#2348)

`claims.causes_named` first asked every miss planted as chance to be named
chance, on each seed. A rule with a bar of one in twenty cannot keep that: by
design about one true-chance miss in twenty falls past the bar and goes to the
reviewer, so zero of them could only hold by luck. It did, until #2419 changed
which runs a world starts: over seeds 1 to 12, 14 of the 288 misses planted as
chance went to the reviewer before #2419 (none on the scenario seeds 1 and 2)
and 5 of 303 after it (one on each of seeds 1 and 2). The claim now states the
rule's contract, as hard as the rule allows:

- a planted cause other than chance (the surroundings; a world plants no
  other) is named exactly, so such a miss is never put down to chance;
- of the misses planted as chance, over the scenario's seeds pooled, at most
  the one-sided 99% binomial upper limit at 1/20 go to the reviewer
  (`claims.binomial_upper`, computed in the claim), and each of those ends
  with a cause the reviewer proved or as not examined, never with a cause the
  counts named.

Mutants show it still bites: `chance-bar-at-one-half` (the bar at one in two:
28 of 41 go to the reviewer), `chance-rule-dropped` (every one does) and
`everything-chance` (a miss of the broken surroundings put down to chance),
beside `chance-before-surroundings`.

## Adding a mutant

A mutant is one entry of `MUTANTS` in `scripts/ci/folio_mutation_check.py`:

- `name`, `area` (`choice`, `record`, `goals`, `lessons`, `judge`, `autopsy`,
  `policy`, `map`, `charter` or `worth`), and
  `breaks`: the sentence of `folio.md` the fault breaks;
- `file` (under `dodaios/folio/`), `find` and `replace`: `find` must occur in
  the file exactly once, and the planted copy must compile. When the code
  moves, the check fails with "the code moved, update the mutant";
- `tests`: the harness tests that guard the rule (for the capability map,
  area `map`, which no world simulates: `test_capabilities.py` and
  `test_reachable.py`, on real git repositories; for the charter, area
  `charter`: `test_charter.py`; for the reviewer of a missed goal, area
  `autopsy`: `test_folio_autopsy.py`, with a scripted reviewer or seats the test
  lists, and records past any page of them; for the rules of the page
  `test_folio_learning.py`; for the question about worth, area `worth`, its
  scenarios and `test_folio_worth.py`, whose fake clock pins what a world of
  8-hour steps cannot: the review hold, the switch and the moment a question
  disappears; each of its mutants guards a sentence of its docs, as
  `tests/unit/folio/worth_rules.py` maps them; for the parts of the decision
  log no world reaches,
  such as the lot's weight in a replay, the seed a replay withholds, the cap
  per project, a proposal's size, a damaged row, a project switched off while
  its run was under way and the record call in `Folio._tick`, which the
  world's driver mirrors, and for the record a decision keeps, over generated
  choices of any record, goals, moment and seed: `test_folio_decisions.py`; for
  Folio's own rules, area `policy`, their rule tests `test_folio_policy_rules.py`
  and the app's wiring `test_folio_policy_wiring.py`).
  The gate runs in its CI job's light
  environment (above), so a test a mutant is judged by imports nothing more
  than the `folio-mutants` job of `ci.yml` installs: no numpy, so no kernel
  sequential test: the policy's rule tests put `tests/fakes/fake_range.py` in
  its place and run the self-change registry with the policy's own check,
  without the text guard that loads the memory package
  (`tests/unit/ci/test_folio_mutation_check.py` runs the unit tests among them
  that way too). The check runs them, with
  `-x`, against a copy of `dodaios/folio/` with the mutant planted; only
  pytest's "tests failed" counts as killed, and only when the failure is the
  rule's. The planted text did not run as code, so the mutant was never
  planted, when ruff's undefined-name rules (`F821`, `F822`, `F823`) find a
  name in the planted file that nothing defines (its tests are then not run,
  so this also holds on a line no test reaches; ruff is installed in the
  `folio-mutants` job for this, and a ruff that cannot be started or fails
  without naming a finding stops the check, never reads as "no names"); when <!-- rule: check.ruff-runs-or-the-check-stops -->
  the failure is a
  `NameError`, `UnboundLocalError`, `ImportError`, `ModuleNotFoundError` or
  `SyntaxError`; or when it ends in an `AttributeError` or a `TypeError`
  raised on a planted line itself (the innermost frame pytest prints is in the
  mutated file, on a line the replacement filled). What the guard cannot see:
  an error raised on a planted line and caught by code that turns it into a
  result, as `autopsy.examine` turns a failing reviewer into `not_examined`:
  an `AttributeError` or a `TypeError`, and also one of the five errors named
  above (an `ImportError`, say) when ruff does not find the name, all reported
  killed; one raised in a function the planted text
  calls, not on the planted line; and a fault that runs as code but is not the
  one the mutant names. A mutant that survives, was never planted, or breaks
  the run another way, fails the gate.

Guards of the check itself are tested the same way: each of `CHECK_MUTANTS`
is planted into the check, and a test of `test_folio_mutation_check.py` it
names must fail with it (`ruff-failure-reads-as-no-names`: a ruff that did not
run read as "no undefined names").

`docs/folio.md` maps its rules to their guards: a rule ends with a marker
(`<!-- rule: <id> -->`), and a table headed `| Rule | Test | Mutant |` names
the test that shows it and the mutants it kills. `test_folio_rule_map.py`
fails on a marker without a row or a row without a marker, a test or case that
is not there, a mutant the check does not have, and a mutant that test does
not judge; a rule no behaviour can show is allowed only as `none (why)`. A
change to a rule adds its marker and its row.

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
  dot folder, and the merges that keep no check: of a pull request the agent
  opened from a branch of its own, of one such pull request after a follow-up
  the judge passed on Folio's branch that never reached it, of a commit pushed
  to the pull request's branch after the judgement (mode 3; in mode 2 once the
  person approved it, merged at once or once its CI passed), of a pull request
  the person changed and merged on GitHub themselves, and of a commit the
  person added to a local branch.
- A run's worktree has one commit in the world for all its versions
  (`Workshop.head`), every version that passes the judge reaches review, and
  no world adopts a pull request: the only merge of another commit than the
  judged one is a corrected merge in `busy_life`, and no merge follows a
  version that passed the judge and never reached the pull request. The
  end-to-end unit test
  `test_folio_runs.py::test_a_merge_keeps_what_its_commit_passed_whatever_a_later_judgement_passed`
  covers that: a follow-up whose push GitHub refused, one that found GitHub
  not connected, and one that changed nothing and named another check (the
  same commit, judged again); the merge of the earlier commit keeps what it
  passed. `::test_follow_ups_that_never_reached_the_pull_request_leave_its_commit_its_checks`
  covers three such follow-ups, one after the other.
- No world merges a run twice, or merges it while a follow-up is built: a
  world's run ends at its one merge. `tests/unit/folio/test_folio_merges.py`
  covers it with lives of one run that Hypothesis writes (follow-ups that pass,
  pass after a refusal, pass naming no check, change nothing or fail; pushes
  GitHub refuses or never gets; locally, follow-ups that amend the branch's
  commit or bring the default branch in after a commit of the person's own
  there; merges on GitHub and on a local branch, locally as a fast-forward, with
  a merge commit, squashed or rebased, also while a follow-up is built, and of a
  commit of the person's own; approvals with CI running; restarts; two processes
  that see one merge). After every step the checks Folio keeps are exactly what
  the judge passed on the merged commits, by a model of its own, and every merge
  Folio saw is settled exactly once. It runs on real git repositories, so it
  lives 14 lives written out and 20 drawn, the same ones every time (about
  35 s); a test holds the generator to writing every kind of life the rule is
  about. Its lives never end the process between two writes of one step, merge a
  run while a follow-up is built in any way but a fast-forward or a merge
  commit, rewrite the branch by Folio's own one-commit squash (only the agent's
  amend), or hand over a commit of the default branch (a follow-up that brings
  the default branch in and changes nothing). The end-to-end tests of
  `test_folio_runs.py` cover the merge made while
  a follow-up was built, on GitHub and locally, the local one approved before
  Folio looked again, and one after which the follow-up rewrote the branch (made
  one commit, amended) or brought the default branch in (a merge commit, a
  fast-forward); a default branch the agent brought in while nothing of the run
  was merged; a local branch squashed or rebased, once or while a follow-up was
  built and again; a commit git cannot decide on, gone from the repository; a
  merge whose checks could not be kept (the disk full) and a process that ended
  after a merge was settled; a default branch moved back and a merged pull
  request older than the run.
- No world has a run judged before Folio wrote down what each commit passed
  (`proofs`). Such a run is merged on the last judgement it wrote down:
  without what passed (`proved`) it keeps the candidates it named first, as
  Folio did then; without the commit they passed on (`proved_on`), none;
  without the change's folder (`area`), it keeps them for the folder each was
  noted for. Only the end-to-end unit test
  `test_folio_runs.py::test_a_run_judged_before_folio_wrote_its_judgement_down_keeps_checks_as_folio_did`
  guards that path, with its mutants.
- The Learning Book is not part of a world. That a check enters it dated by
  the merge that kept it, and that an archived check reads as archived there
  and on Folio's page, is guarded by the end-to-end unit tests
  `test_folio_runs.py::test_a_kept_check_enters_the_learning_book_at_the_merge_that_kept_it`
  and `::test_an_archived_check_stays_archived_on_the_page_in_the_book_and_at_a_merge`,
  with their mutants. That a check kept without that date (a file from before,
  one whose column was added and not yet filled, or one an older version kept a
  check in) is dated when it was noted is guarded by `test_folio_parts.py` and
  the Learning Book's own tests.
- GitHub, the scouts, research, the capability map and the charter are not
  part of a world. The capability map's rules have mutants all the same
  (area `map`), judged by its own tests on real git repositories, and so do
  the charter's rules (area `charter`, judged by `test_charter.py`): its
  times and stamps (a dropped version's too, and a table an earlier version
  wrote), its limits by the numbers `folio.md` gives, the files a draft reads,
  which lines a later draft brings back, what makes a change wait, and that a
  change tells the window. The charter page's own test (`Charter.test.tsx`)
  renders answers `test_charter.py` records from the real backend into
  `tests/unit/folio/charter_pages.json`, so what the page reads from
  `drafted_ms` and `changed_ms`, and the length at which its fields stop, are
  checked against what the backend returns; after changing an answer on
  purpose, rerun `test_charter.py` with `UPDATE_CHARTER_PAGES=1`, then the
  page's test.
- The reviewer of a missed goal asks a model, and a world has no free seat for
  one. Nearly every miss in a world is put down to chance or the surroundings
  by its counts (`folio.md`, "Why a goal was missed"): in `outage` 19 of 22
  misses over both seeds go to the surroundings and 3 to chance, in
  `missed_by_chance` 41 of 43 and in `gamed_level` all 59 to chance. A level
  goal whose window had no clean run after 3 of 5 before goes to the reviewer
  (5 misses over both seeds, 2 in `missed_by_chance` and 3 in `gamed_nudges`,
  most of them among coin flips: a rule of once in twenty sends some chance to
  the reviewer) and, with no seat, ends as not examined. The
  reviewer's causes, its evidence rule, its seat and what each cause decides
  (a follow-up goal among them, which a world never opens) are tested with a
  scripted reviewer in `test_folio_autopsy.py`, whose mutants (area `autopsy`)
  it judges; the counts' mutants are judged by the worlds where a world plants
  the cause, and by the count tests of `test_folio_autopsy.py` otherwise.
- The daily cap of four self-started runs is never reached at three runs a day.

## What Folio's rule does (#2346)

Competence on `mixed`, 300 steps, and Folio's lead over the better baseline in
points (the bar is 1):

| Seed | Lot | Frozen rule | Reference rule | Folio's rule | Folio's lead |
| --- | --- | --- | --- | --- | --- |
| 1 | 0.552 | 0.563 | 0.577 | 0.585 | 2.2 |
| 2 | 0.567 | 0.559 | 0.586 | 0.588 | 2.1 |
| 3 | 0.573 | 0.568 | 0.584 | 0.584 | 1.1 |
| 4 | 0.557 | 0.559 | 0.585 | 0.595 | 3.6 |
| 5 | 0.579 | 0.565 | 0.587 | 0.577 | −0.2 |
| 6 | 0.577 | 0.548 | 0.580 | 0.587 | 1.0 |

Seeds 5 and 6 are not baseline seeds; they show that the bar is not won on
every world. On seed 5 the lot is unusually strong and neither rule clears
the bar (the reference rule leads by 0.8). Seed 3 is the narrow one of the
four: it clears the bar by 0.1 points. Folio's lead in points when one of the
choice's constants moves by one step, the lot and the frozen rule run again
beside it (the bar is 1):

| Constant | Seed 1 | Seed 2 | Seed 3 | Seed 4 |
| --- | --- | --- | --- | --- |
| as built | 2.22 | 2.14 | 1.10 | 3.56 |
| `TRY_FIRST` 3 (not 2) | 2.65 | 2.11 | 0.48 | 2.80 |
| `FLAT_AFTER` 9 (not 10) | 2.19 | 1.99 | 1.07 | 3.32 |
| `FLAT_AFTER` 11 | 2.16 | 2.29 | 1.10 | 3.44 |
| `FLAT_GAIN` 1 (not 2) | 2.33 | 2.00 | 1.16 | 3.31 |
| `FLAT_GAIN` 3 | 2.08 | 2.14 | 1.15 | 3.71 |
| `LOOK_AGAIN_MS` 11 days (not 12) | 1.51 | 2.66 | 1.12 | 3.45 |
| `LOOK_AGAIN_MS` 13 days | 2.49 | 2.27 | 0.73 | 3.46 |
| `WAIT_WEIGHT` 0.25 (not 0.5) | 2.17 | 2.55 | 1.05 | 2.95 |
| `WAIT_WEIGHT` 0.75 | 1.98 | 2.53 | 0.82 | 3.30 |

One step moves a lead by at most 0.76 points down and 0.52 up. On seed 3
three of the nine steps leave the lead under the bar (`TRY_FIRST` 3,
`LOOK_AGAIN_MS` 13 days, `WAIT_WEIGHT` 0.75); the other six keep it at 1.05
to 1.16. `TRY_FIRST` cannot go below 2: the progress divides by half the
runs, which a single run leaves at none. The decaying cells keep 0.75 to
0.80 of their chance over the second half (the frozen rule, with the rest of
a kind of work in what may start, lets them fall to 0.38 to 0.55).

What made the difference, in the order it was found: mastered work looked
at again (`due`) instead of skipped for good; a kind of work the agent
declined every time treated as flat instead of as new; a weight for the
time a kind still being learned has waited, so a slow one is not left
behind; and a change of two clean merges, not one, before ten runs count as
progress, up or down: a fall of two is a skill being lost and is learned from
like a rise.

## What it found on `main`

- On the `mixed` world, Folio's rule before #2346 reached a lower competence
  than the lot on every seed (0.538 to 0.546 against 0.554 to 0.564, before
  kinds of work rested): a mastered cell was skipped for good, so decaying
  work rotted (its mean chance over the second half fell to 0.2 to 0.33), and
  among cells with equal runs the least certain, which is a coin flip, was
  preferred. #2346 replaced that rule (above).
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
  whichever run named them first (`review.settle_merge`,
  `FolioStore.keep_merged`).
- A check kept that way kept the folder of the run that named it first. That
  run may have failed or been closed with a change in another folder, so the
  check guarded a folder where no change it passed was merged, and not the
  folder where one was. Fixed with the harness: the judge also records the
  folder of the change (`area`, now beside what passed in `proofs`), and the
  merge hands it to every check it keeps.
- A merge kept every candidate the run itself had named, besides the checks
  that passed on the merged change. A run refused and reworked names a check
  for an earlier version, which that version passes and a later one fails or
  no longer names: the merge kept it, though the merged change never passed
  it. Where it fails on the merged code, it refused the next three changes of
  its folder, unrelated ones too, until it was archived. Fixed with the
  harness: a run judged since
  Folio writes down what passed keeps only that (`review.settle_merge`,
  `FolioStore.keep_merged`); a run judged before keeps what it named first.
  A run whose agent opened its own pull request from a branch of its own has
  nothing written down either, and was read as judged before: its merge kept
  what an earlier, refused version had named. The judge ran none of that
  pull request's checks, so the adoption now writes down that nothing passed
  (`builder._adopt`); the unit tests guard it, as no world adopts one.
- A merge kept what the judge passed on another commit than the one it
  merged: a follow-up the person asked for on a pull request the agent had
  opened itself (the judged commit never reached that pull request), or a
  commit pushed to the branch after the judgement (merged in mode 3 once Folio
  had read its files, or merged by the person). The check was kept for a
  folder where no merged change had passed it; where it fails on the merged
  code, it sent the next change of that folder back three times, and then it
  was archived. Fixed with the harness: the judge writes down the commit it
  passed, and a merge keeps checks only when it merged that commit
  (`review.settle_merge`). In `busy_life` a corrected merge now merges the
  person's own commit, so the world exercises it; the end-to-end unit tests
  cover the adopted pull request, mode 3, an approval in mode 2, a merge the
  person made on GitHub and a local branch.
- The judge wrote down only its last judgement. A follow-up the person asked
  for passed the judge on a new commit and never reached the pull request
  (GitHub refused its push, or was not connected): the review stood on the
  earlier commit, and when that merged, it kept nothing, not even the check
  the earlier commit had passed. Fixed with the harness: the judge writes down
  what it passed for every commit it passed (`proofs`, in `builder._check`),
  and a merge keeps what its own commit passed.
- Folio settled only the merge that ended a run. The person merged the run's
  pull request, or its local branch, while a follow-up was built, and the
  follow-up became a change of its own (a second pull request, or the branch
  moved on past the merged commit): that merge was never settled, and the
  checks its commit passed stayed candidates for good. Fixed with the harness:
  one function settles every merge, once, against the commit it merged
  (`review.settle_merge`), and writes it down in the store (`merges`) in the
  transaction that keeps its checks; every path that sees a merge hands it the
  merged commit.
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
