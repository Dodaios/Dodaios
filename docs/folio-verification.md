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
| `tests/folio_world/taste.py` | The taste world (#2361): Folio's opportunity round, drafting and feature bets against a person whose answers per cell of bets are planted, and its claims. |
| `tests/unit/folio/test_folio_world_scenarios.py` | One scenario per roadmap property. |
| `tests/unit/folio/test_folio_world_baselines.py` | The bar a choice rule must clear, and the witness that it can be cleared. |
| `tests/unit/folio/test_folio_world_properties.py` | The invariants of `folio.md` over generated worlds and records (Hypothesis). |
| `tests/unit/folio/test_folio_world_harness.py` | The harness itself: determinism, the seal, the truth, the facts cache. |
| `scripts/ci/folio_mutation_check.py` | The mutation check, the `folio-mutants` gate. |

```bash
python -m pytest tests/unit/folio/test_folio_world_*.py          # about 100 s on one core
python scripts/ci/folio_mutation_check.py --always               # about 3 minutes, 2 jobs
python scripts/ci/folio_mutation_check.py --list                 # the mutants
python scripts/ci/run_gates.py --only folio-mutants              # as CI runs it
```

The scenario, baseline and property tests run in the normal test tier on every
pull request. The gate runs when anything under `dodaios/folio/`,
`tests/folio_world/`, the harness tests, the capability map's tests, the
opportunity round's tests, `tests/unit/folio/test_folio_learning.py` (it
judges the mutants of what the page carries), `tests/unit/folio/test_bets.py`
(it judges the mutants of the feature bets), `tests/unit/folio/test_taste.py`
(it judges, with the taste world, the mutants of what the person's decisions
teach) or the check itself changed since
the merge base (`origin/main` without `--base`), and skips otherwise.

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
critic), and the run ends through `builder.publish` and `review.settle`,
`builder.fail`, `builder.decline` or `builder.hold`, which remove its worktree.
Then 8 hours pass.

**The driver mirrors one part.** The supervisor that holds the conversation
with the coding agent (`builder._execute`) asks a model, so the world plays it:
it counts follow-up orders, holds a run whose coding CLI fails and keeps the
summary of accepted work. If a change moves `Folio._tick` or `_execute`, the
driver must move with it in the same pull request; the harness is only as true
as that mirror. Everything else a run does is Folio's own code.

How a run ends, in the world: it merges as built when its luck is below its
chance; a merge is "corrected" for a share of runs (`corrected_share`); an
impossible cell declines; a failure is closed for a share of runs
(`closed_share`); during an outage half the runs are held (the coding CLI
fails) and the rest fail (the CI is broken).

What the judge sees: every run changes a file of its kind of work and its own
test file, and names that test file as its `CHECK:`
(`pytest <source>/test_<kind>_<level>.py`). The project's tests
(`python -m pytest`) pass exactly when the change is sound: it merges, or it is
closed with a sound change; a run that fails fails them. In the
`reusable_checks` world, half the failing changes also break what a merged
change of another kind of work from the same source proved (`regressions`), so
the check that proved it fails on them; and one kind of work's test file is
renamed once its check was kept (`rot`), so that check fails on every later
change of its folder. During an outage every command fails. A planted lesson moves the chance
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
  of it. The person's choices have a stream of their own.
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
| A check a merged change passed is kept, whichever run named it first | — | `reusable_checks`, `mixed` | passes (fixed with the harness) |
| Kept checks judge every later change of their folder first, and no other | — | `reusable_checks`, `busy_life` | passes |
| A mistake a check caught once is caught again | — | `reusable_checks` | passes |
| A check that keeps failing is archived by the rule, and judges nothing after | — | `reusable_checks`, `busy_life`, `outage` | passes |
| Every run removes its worktree | — | every world | passes |
| The person's planted preference is learned within 24 decisions | #2361 | taste | passes |
| A coin-flip cell is not learned as a preference | #2361 | taste | passes |
| One chosen slot in three goes to a cell drawn by lot | #2361 | taste | passes |
| A resting cell gets no slot; the person's reasons are kept word for word and shown to later rounds | #2361 | taste | passes |

A scenario that could pass by having nothing to judge first asserts, without
a mark, that its world produces the case: a rest that ends early, a goal gamed
against an honest baseline, a goal missed in an outage, enough measured
predictions to count a hit rate, a check first named by a run that did not
merge, five regressions a kept check stops, a check the world broke for good.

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

- `name`, `area` (`choice`, `record`, `goals`, `lessons`, `judge`, `map`,
  `opportunities`, `bets` or `taste`), and `breaks`: the sentence of `folio.md`
  the fault breaks;
- `file` (under `dodaios/folio/`), `find` and `replace`: `find` must occur in
  the file exactly once, and the planted copy must compile. When the code
  moves, the check fails with "the code moved, update the mutant";
- `tests`: the harness tests that guard the rule (for the capability map,
  area `map`, which no world simulates: `test_capabilities.py` and
  `test_reachable.py`, on real git repositories; for the opportunity round,
  area `opportunities`: `test_opportunities.py`, also for the seat rule of
  `capacity.py` it shares with research; for the feature bets, area `bets`:
  `test_bets.py`, on `folio.db` and once end to end with real git and the
  scripted coding agent; for what the person's decisions teach, area `taste`:
  `test_taste.py` and the taste world's scenarios). The check runs them, with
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
- GitHub, the scouts, research, the capability map, the charter and the
  opportunity round are not part of a world. The capability map's rules have
  mutants all the same (area `map`), judged by its own tests on real git
  repositories, and so do the opportunity round's (area `opportunities`, judged
  by `test_opportunities.py`): its rules are about one round's candidates, the
  charter and the map, none of which a world plays.
- Feature bets are not part of a world either: a world proposes no bet, and
  every proposal it makes is upkeep, so the shares of self-started work
  (`bets.within_shares`, mirrored in `policies.admitted`) leave its choice as
  it was. Their rules have mutants (area `bets`), judged by `test_bets.py`.
  The taste world (below) runs them for its own claims, apart from the loop.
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
- A kept check is archived by its net count: the failure that puts its
  failures 3 above its passes. A check that proved many changes and then
  breaks for good refuses every change of its folder until it has failed as
  often as it passed, plus 3; a sound check that guards work the agents keep
  getting wrong is archived though nothing is wrong with it. In
  `reusable_checks` the check the world breaks had passed nothing yet and
  refused 3 changes, 1 or 2 of which would have merged. The harness checks the
  rule as written; whether recent failures should weigh more is left to the
  roadmap.

## The taste world (#2361)

`tests/folio_world/taste.py` is a world of its own, apart from the loop's: one
round of discovery a week for 50 weeks, on the simulated clock and ids and
behind the same seal. Its model writes one candidate in each of six cells of
bets, each in made-up words no other candidate has, so novelty and resemblance
never stand in for taste, and in an order it shuffles every round (seeded): the
place of a cell's candidate in the answer says nothing about the cell, so only
the person's decisions can lift the liked cell. (Written in a fixed order with
the liked cell first, a ranking that ignored the person's decisions held the
first slot for it in 38 of 42 rounds on seed 1, and the claim proved nothing.) Folio's own round (`Opportunities.round`) checks,
chooses and ranks them, and its drafting (`Opportunities.cases`) turns the
chosen into cases. A planted person then decides every waiting case, oldest
first, through Folio's own `bets.py`; a case they take goes on to its
prototype, trial and end, the world playing the runs those queue. A "no" or a
stop comes with a reason with spaces and a line break, as people type.

| Cell | Nature | The chance of each "yes" (take the case, take it further, use the trial) |
| --- | --- | --- |
| `need` × `automate` | liked: the planted preference | 0.9 |
| `transfer` × `combine` | noise | 0.5, a coin flip |
| four others | disliked | 0.1 |

Each cell's answers come from a stream seeded by the world's seed and the cell,
so the k-th case of a cell meets the same answers whatever chose it.

| Constant | Value | Why |
| --- | --- | --- |
| `taste.LEARN_WITHIN` | 24 decisions | Eight rounds of three cases. From then on the claim is judged on every round in which the record could choose the liked cell: the lot did not draw it, and the person's decisions do not rest it (33 to 42 of the 42 rounds after it, on seeds 1 to 8). Where the lot holds the liked cell, the record's first slot rightly goes to its next best. |
| `taste.LEARNED_SHARE` | 0.85 | The slot the record chooses first goes to the liked cell in at least 85 of 100 of those rounds. On seeds 1 to 8 it held all of them; a ranking that ignores the person's decisions holds 17 of 35 (seed 1) and 15 of 35 (seed 2). A run of the liked cell's "no"s (one in ten each) may cost it a round now and then. |
| `taste.NOISE_SHARE` | 0.1 | The coin flip holds that slot in at most one round in ten; on seeds 1 to 8 it held none. |
| `taste.REST_AFTER`, `REST_MS` | 3, 28 days | The issue's rule, written down in the world and not read from `record.py`: three cases in a row turned down rest a cell from the third "no"; only cases decided after the cell's newest kept bet count. |
| `taste.LOT_SHARE`, `LOT_TOLERANCE` | 1/3, 0.02 | Every third slot is the lot's, counted over the project's cases; over about 140 chosen slots the share is a third up to the slots a round could not fill. |

Its claims read the trace only: which cell held which chosen slot and which was
drawn, which cells each round said rest (their candidates stayed `passed` with
`reason.code` `cell_rests`), the person's decisions in order with their times
and the times their bets were kept, and their reasons as given, as kept and as
later rounds were shown them. Which cells should rest is worked out from the
person's decisions by the world's own rule (`taste.should_rest`), never asked of
`record.py`: `rests_hold` fails when a round rests other cells than those, or
gives one of those a slot. (Read from the code under test instead, a rest after
one "no" passed it on seeds 1 and 2.) A world in which no cell ever rests or the
person never says no fails the claim rather than passing it.
