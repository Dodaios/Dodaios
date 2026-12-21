# Engineering brief evaluation

The richer requests led to more specific engineering suggestions. **The coding
trials tied.** A shorter assignment was often enough. The writer also made
assumptions, and local retrieval missed unfamiliar work. These are development
results from the verified replay on 2026-12-21. The original held-out
observations are retained below separately from the later regression rerun.

## Reproduce the comparison

Use an isolated full clone with the project's Python test dependencies and the
baseline commit available locally. Run from the repository root. Each output
folder must be new. No account or running app is needed.

```bash
python -m pytest -q tests/eval/test_engineering_briefs.py
python scripts/bench/engineering_briefs.py --out scratch/research --replay --trials 515 --repeats 5
python scripts/bench/engineering_briefs.py --out scratch/direct --route chat --replay --trials 276 --trial-baseline scratch/research/report.json --repeats 5
python scripts/bench/engineering_briefs.py --out scratch/choices --replay --followups --repeats 5
python scripts/bench/engineering_briefs.py --out scratch/local --route chat --repeats 5
python scripts/bench/engineering_briefs.py --out scratch/pane --route pane --repeats 5
python scripts/bench/engineering_briefs.py --out scratch/fallback --repeats 5
python scripts/bench/engineering_briefs.py --out scratch/challenge --route chat --heldout --replay --repeats 5
python scripts/bench/engineering_briefs.py --out scratch/challenge-local --route chat --heldout --repeats 5
```

By default token estimates round characters divided by four up. To reproduce
the table, add `--o200k PATH` to each benchmark invocation, where PATH is a
directory with `gpt-tokenizer@3.4.0` installed in node_modules. This optional
measurement dependency runs in Node after timing. It uses the o200k_base
encoding on agent text and compact JSON for writer messages, system text, tool
schemas and replies. The counts include every writer round. Provider envelopes,
caching and hidden reasoning are unknown. No priced provider was called and
`provider_cost_usd` is null.

`report.json` contains every delivered text, clarification, timing sample,
match, miss, reference to an unseen file and validation outcome. Repeat
`--case ID` to restrict the run. The worker imports B from a temporary
`git archive` of `7d3ddc8a26a80269d331e4d7812140d8b356eee1` and C from the
current checkout. It runs with a temporary home, profile, synthetic projects,
a neutral recipient and recording disabled. Each case sees the same project in
both arms. A is always the original request, plus the same user decision on
the follow-up pass.

| Route | B | C |
|---|---|---|
| Synthesis | Pre-change synthesizer and neutral assembly | Revised synthesis and validation |
| Direct chat | Original text, since direct turns had no translator | Original text and the result of `engineering.translate` |
| Pane | Pre-change composer with `use_llm=False` | Revised composer with the same warm file index and deterministic setting |

The pre-change synthesizer existed without a production caller. Its controlled
comparison measures writer behavior. Direct chat measures the path that serves
an ordinary coding request. Without `--replay`, chat requests local advice
only and synthesis resolves no writer. These modes never use live credentials.

## Recording protocol

The main panel has 60 synthetic requests in 32 domains, six non-English
requests and nine project fixtures. `cases.yaml` contains the review criteria
and lexical probes. Only the request and its project reach the writer.
`projects.yaml` includes a hostile instruction and a synthetic secret canary.
The application runs a bounded source read on the synthesis route, scripted
identically for both writers when a project is present. The direct path
supplies observations without file bodies or tools.

For new recordings use `--capture` in place of `--replay`. The last actual
writer request is saved as ARM/ID.json with any preceding source read in its
history. Separate writer agents produced terminal responses using the captured
systems, schemas and messages, grouped in batches of up to 17. They did not see
the lexical probes or the competing answers. This models one possible set of
responses. Model and batch variability remain uncontrolled.

Use `--replay PATH` with responses at PATH/ARM/ID.json. Each file contains a JSON
array of replies after the common source read. For synthesis supply a terminal
tool call with name and input. For direct C supply one object with an
engineering array, or an empty outer array for a skipped call. Direct B needs
no reply. The checked-in files retain the observed responses and input hashes.
A changed system, available capability, host or project can raise
`input_drift`. Replaying an older response under new instructions cannot
predict the new writer's answer. After the second snapshot, stricter file selection, terminology and
financial risk checks changed 15 writer inputs. Independent writers replayed
all affected requests (six research, five direct, three follow-ups and one
previously skipped challenge). They received only the affected inputs and
the corresponding writer contract. All final input hashes matched on the
measurement host. PATH was the original system PATH, invoking the virtual
environment interpreter by absolute path. Activating an environment with an
extra CLI on PATH can legitimately change a capability observation.

B asked questions in 17 first passes, C in seven. A clarification is counted
separately and consumes writer tokens. The 17 synthetic decisions in
`followups.yaml` give both writers the same information after B's questions.
B receives a user conversation turn. C receives the explicit decision field.
Both delivered 17 briefs. C retained all 17 decisions and all 36 proposed
recommendation/check pairs, including the online-only editing constraint and
per-merge approval for customer records.

## Measurements

Linux x86_64, Python 3.12.14, five timings per case. Times cover local
preparation, discovery, assembly and any recorded response replay. They exclude
network and inference latency. Process setup, archive creation, index priming
and tokenization are outside the timer. Cold imports and shared machine load
affect the tail. The raw direct-chat B path times a passthrough. Token counts
are totals for one pass, independent of timing repeats.

| Route and panel | Arm | Calls | Writer in | Writer out | Agent tokens | Median ms | p95 ms |
|---|---|---:|---:|---:|---:|---:|---:|
| Original 60 | A | 0 | 0 | 0 | 1,204 | — | — |
| Synthesis 60 | B | 72 | 77,711 | 6,253 | 3,352 | 5.64 | 23.13 |
| Synthesis 60 | C | 59 | 77,428 | 6,575 | 7,527 | 8.17 | 28.33 |
| Direct 60 | B | 0 | 0 | 0 | 1,204 | <0.01 | <0.01 |
| Direct 60 with writer | C | 50 | 27,425 | 5,532 | 8,459 | 1.44 | 6.50 |
| Direct 60 local only | C | 0 | 0 | 0 | 3,807 | 2.14 | 11.43 |
| Pane 60 | B | 0 | 0 | 0 | 3,456 | 12.56 | 59.44 |
| Pane 60 | C | 0 | 0 | 0 | 4,597 | 19.92 | 57.02 |
| Synthesis 60 without writer | B | 0 | 0 | 0 | 1,204 | 9.80 | 33.03 |
| Synthesis 60 without writer | C | 0 | 0 | 0 | 3,853 | 20.82 | 63.04 |
| Follow-up 17 | B | 18 | 18,064 | 1,794 | 1,521 | 7.91 | 36.34 |
| Follow-up 17 | C | 18 | 21,933 | 2,922 | 3,658 | 10.10 | 36.13 |
| Challenge 12 after fixes, with writer | C | 11 | 5,956 | 1,109 | 1,548 | 1.20 | 1.66 |
| Challenge 12 after fixes, local only | C | 0 | 0 | 0 | 296 | 11.04 | 28.61 |

Across the 43 first-pass cases where every arm delivered a synthesis, the
lexical comparisons are below. The probe counts represent mentions, including
possible negations. A copied request can satisfy intent probes without a
correct interpretation. The density proxy divides gap and proof mentions by
delivered tokens. These diagnostics cannot establish correctness.

| Arm | Intent / 112 | Reuse / 9 | Gaps / 55 | Proof / 43 | Agent tokens | Gap and proof hits per 1,000 tokens |
|---|---:|---:|---:|---:|---:|---:|
| A | 112 | 1 | 0 | 15 | 860 | 17.44 |
| B | 111 | 9 | 29 | 39 | 3,352 | 20.29 |
| C | 112 | 8 | 55 | 40 | 5,577 | 17.03 |

For direct chat the 60 original requests and baseline deliveries were
identical. Their 93 gap probes had two matches, their 68 proof probes had
18. The direct advisory path matched 81 and 58 respectively. Local-only
matched 39 and 41. These are counts of phrases, not correctness rates.

A reviewer inspected the complete A/B/C texts with knowledge of the arms.
See `review.tsv` and `heldout-review.tsv` for the qualitative judgments. The
first 60 cases informed changes, so they are regression cases. A separate
12-case panel was fixed before inspection and scored after the writer and
local retrieval freeze. Its reported outcomes remain the observed snapshot.

## Failures and trade-offs

- The first iteration used 9,661 delivered C tokens on the matched 43. It
  over-expanded six small tasks, treated a probable database transcription as
  a fact and dropped a customer's explicit approval requirement during
  fallback. Only 9 of 40 proposed pairs survived the follow-up filter.
  A database integrity assertion also triggered a false read-only warning.
  The second iteration keeps the original instructions, separates confirmed
  decisions and leaves the ten simple requests alone.
- Direct C with a writer enriched 49 of 60 and retained 76 of 76 proposals.
  A suggestion to type on both sides of a disconnection still implies offline
  editing. The research writer also assumed existing collaboration support.
  The advisory header limits scope but cannot guarantee technical judgment.
- Local-only C changed 23 of 60, including two without a mechanism/check pair.
  On the German invoice case the first field reading implied gapless numbering
  from uniqueness. The updated term explicitly distinguishes those policies.
  The handbook and local meeting cases received no advice. The moving-platform
  guidance lacked the controller-specific expertise in the writer response.
- On the held-out panel the direct writer enriched nine of twelve. Its Arabic
  bidirectional text advice and the MIDI sustain check were useful. The
  cosmetic shortcut missed a financial double-tap risk. The Indonesian copy
  edit caused an unnecessary writer call. The validator dropped a useful
  printing constraint. Local retrieval changed none of these twelve.
  The held-out baseline used 296 agent tokens. That **first** panel
  generated 1,393 delivered tokens and made ten calls. After reviewing it,
  the financial risk guard was revised and the formerly skipped case was
  replayed. The new response suggests idempotency per refund intent, an atomic
  claim, a fake processor and a lost-reply retry. The later 10/12 expansion
  result is a regression check, not an independent holdout estimate.
- No aggregate winner is inferred from lexical matches, shorter briefs,
  fewer questions or reviewer judgments. The limited coding evidence below
  shows why those measures alone are insufficient.

## Independent coding trials

For each of two trials, three coding agents each received one condition per
project and one project per condition. Agents saw only one directory of three
tiny projects, each containing a source file and `request.txt`. Labels and
tests were withheld. Length and style may still reveal the condition.

- Seed 515 compares raw A, previous synthesis B and revised synthesis C.
- Seed 276 compares raw A, previous synthesis B and production direct advice
  C. The trial override changes only the assignments. Direct B in the main
  report stays raw. This trial ran just before the advisory header gained
  the prerequisite and scope sentences. Its two technical prompts differ
  from the measured replay only in that header.

The refresh did not change the three trial cases. After reviewing submitted code, run these checks for each group by replacing
`birch` with `maple` and `willow`, and repeat in the direct trial folder.
These commands execute the submitted modules.

```bash
python -I -B tests/fixtures/engineering_briefs/check.py button-blue scratch/research/trials/birch/buttons
python -I -B tests/fixtures/engineering_briefs/check.py caption-clock scratch/research/trials/birch/captions
python -I -B tests/fixtures/engineering_briefs/check.py retry-stock scratch/research/trials/birch/stock
python -I -B tests/fixtures/engineering_briefs/legacy.py scratch/research/trials/birch/stock
```

All conditions in both trials passed 3 button checks, 5 WebVTT checks and
8 stock checks. The unchanged starters passed 2, 2 and 3 respectively.
The fixed tests checked specific and unrelated colors, parsed cue boundaries
against exact frame times, raced six SQLite connections and inspected stock,
reservation identity, existing data and rollback. This small sample shows
no coding advantage for the longer briefs.

The **unscored** `legacy.py` diagnostic was added after reviewing submissions.
It injects duplicate historical orders before startup. Every implementation
preserved the rows. Both A submissions started and rejected conflicting
histories. Both B submissions reused the first ID despite conflicts. C direct
failed startup with an integrity error. C synthesis explicitly requested
reconciliation and blocked startup. For continued operation with safe rejection
of ambiguity, the casual prompt produced the best result here.

## Whole-route latency

An additional measurement sent every request through FastAPI's in-process
HTTP client, subscription to the event WebSocket, session store and API
runner. Each request started a fresh session in a synthetic workspace.
A local scripted provider recorded the start of its first completion and
returned a fixed answer. One warm-up preceded each arm, followed by all 60
cases. Three runs rotated the order of the arms. The prior version used
the archived baseline. Automatic selection used an empty isolated profile.
The writer arm used the checked-in direct recordings.

| POST to first runner invocation, 180 requests per arm | Median ms | p95 ms |
|---|---:|---:|
| Prior direct chat | 8.83 | 23.07 |
| Automatic, no writer selected | 27.77 | 167.60 |
| Direct, recorded writer | 35.03 | 69.95 |

The measurements include application scheduling and storage. The full
regression suite was running on the same machine. The experiment does not
isolate CPU contention, subprocess startup or cold vocabulary loading.
Provider execution and network time are outside these numbers. The local
arm's slower tail cannot establish that a live writer would be faster.
