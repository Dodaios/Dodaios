# Agent briefs

A coding agent that Dodaios starts gets one thing from the conversation it came
out of: the brief. This page says what happens to a brief between the moment
someone asks for work and the moment the result comes back.

For direct coding messages see [Engineering briefs](engineering-briefs.md).
That page covers automatic advice, opt-in research, repository evidence and
how to reproduce the comparison. The following sections describe handoffs.

Four places write briefs for coding agents: the assistant in its chat, the
voice model in a call, the composer that turns a spoken sentence into a prompt
for a terminal pane, and a society agent that opens a coding thread. All four
pass the same steps, in `dodaios/briefs/`.

## Why it works this way

The steps follow what was measured on coding agents and what the model vendors
publish about their own models:

- A missing fact costs an agent more than plain wording. Replacing an everyday
  word with a technical synonym did not change results in studies; leaving out
  the wanted behaviour did. So nothing here polishes wording. It finds the facts
  a request leaves open. One kind of word is a fact, though: the name of the
  thing. "The animation jumps between the two points" does not say which part
  of the code is meant; "keyframe interpolation" does, because that is what
  the code, its tests and its documentation call it (see "The terms of their
  field" below).
- Rewriting a request helps only with facts read from the repository. A
  detail added from memory made results worse than no rewrite.
- A test that fails before the change is the strongest single hint an agent
  can get. Every vendor's guide asks for a checkable end.
- Agents rarely ask on their own. One round of questions before the start wins
  back most of what an underspecified task loses.
- An agent's "done" is a claim. Claims of completion were wrong often enough
  in measurements that they must be checked against what the run left behind.
- The vendors disagree on a few points (whether to ask for verification,
  whether to ask for a plan first, which part of a prompt goes last), so one
  wording does not fit every model.

## Before the brief is written

If a second writer helps with a slow spoken brief, both writers use the same
project evidence, preferences and terms. The composer reads these once for
the order, off the event loop. A new order gets a fresh reading.

When the writer wants facts from the repository first, it can optionally ask for
them: `delegate` with `options.prepare`, the target and what the person wants as
the task. Nothing is sent. The answer, the *brief kit*, returns high-signal facts
only (no prescriptive checklists):

| Part | What it is |
|---|---|
| Starting points | Files whose names and contents fit the request, with the lines that made them fit. Candidates for the writer to choose from. |
| Project decisions | Matching active rules, reasons and source event ids, with conflicting words when detected. |
| Project checks | The commands the project's own files call the end of a change (its instruction files first, then its manifests). |
| What their words mean | Entries of the project's glossary for words the person used. |
| Their field | The field of work the request belongs to and that field's terms for what the person described in everyday words. |
| Recipient | A concise note on the receiving model family. |
| Effort | The effort the job calls for, when the person named none. |

### Project decisions

A person can tell the lead to remember a project rule and why it matters.
For example, “Never use Redis. The app must work offline.” The lead can
call `delegate` with target `coding_agent`, the task, an absolute
`options.folder` and a value like this in `options.project_decision`.

```json
{"rule": "Never use Redis", "reason": "The app must work offline", "paths": ["cache.py"]}
```

Saving a choice starts no work. The tool checks the original message in
the current lead turn. Both rule and reason must be exact quotes from the
person, each on one line of at most 240 characters. The project must be
registered locally or named by absolute path in that message. Up to eight
repository-relative paths can narrow the rule. To replace a rule, the
person names its `decision:…` id and the lead supplies that id as
`supersedes` alongside the new rule. The old entry remains on record.

The local `project_decisions.db` groups decisions by repository identity
(origin without credentials or the main checkout for a local repository).
There is room for 128 active rules per repository. The kit returns up to
four matches by path or topic, prioritizing direct conflicts. The order
“Use Redis in cache.py” conflicts with the example above. This comparison
recognizes a limited set of direct actions and negations in English, German,
Spanish, Portuguese and Chinese. The object of a rule (such as a library
name) must match literally. Paraphrases and conflicts implied only by the
implementation can pass. The worker receives matching
decisions with the brief where space permits. The ticket keeps the selected
rules for review. The lead can follow `recall("decision:…")` to the source
event (see [recall](lead-recall.md)).

### The glossary

People do not call things what the code calls them, least of all when they
dictate. When a writer works out what a word of the person stands for, it
passes that with the hand-off (`options.resolved`), and it is kept per project.
The next request that uses the word, also misheard, starts from it.

An entry is a word or a short name of up to four words. In real use writers
also stored sentences and rules ("the agent should ask you first", stored with
a wrong reason as its meaning); such an entry would be matched into later
briefs and carry its decision along. Longer entries are not remembered, and
one stored before the limit is left out of the kit.

The assistant shows the learned words with `agent-briefs-get` and forgets one
with `agent-briefs-forget-word`. They are stored in the app's data folder, one
file per project.

### The terms of their field

People describe what they see; a field of work has a name for it. Someone
editing video says the animation "jumps between the two points" and means
keyframe interpolation; someone running a shop says an order "is charged
twice" and means a payment that is not idempotent. The term is what the code
calls the thing, so it tells the agent which of several things is meant and
what to search for.

Dodaios reads every request against a lexicon of fields of work
(`dodaios/briefs/field_data/`): video editing, audio, 3D graphics, design,
animation, games, web frontends, accessibility, mobile apps, performance,
testing, APIs, databases, concurrency, security, CI and deployment,
networking, accounting, payments, machine learning, data analysis, maps,
embedded devices, time and scheduling, localization, email and messaging, and
documents. Each field has the words that show it and its terms, each with the
everyday phrases people use for it in every supported language and the names
it has in code. People rarely say a phrase the way the lexicon wrote it, so
each term also has a fingerprint: the content words of all its phrases and
names, each weighted by how few terms share it. Three of a term's words close
together describe it in any order ("the voice gets super quiet whenever the
music kicks in" is sidechain ducking). Words of every coding request (script,
file, function, color) are never part of a fingerprint. Where a phrase of the
lexicon and a fingerprint point at different fields, the phrase ranks first.
The reading asks no model, takes a few milliseconds and gives the same answer
for the same words.

Measured on 94 requests written by people who did not write the lexicon
(`tests/fixtures/field_terms_heldout`, the last third written after the last
change to the matcher): a reading was given for 57 and was right for 56, and
none of 75 ordinary coding requests was read as a field. A request in words
the lexicon does not know gets no reading rather than a wrong one; the rule
for model writers below covers it.

The reading goes three ways:

- **To the writer**, in the kit and in the synthesizer's and the voice
  composer's prompt: the field and, for each phrase of the person's, the term
  and what it means.
- **Into the repository search**: the names the terms have in code join the
  search for starting points, so a request in everyday words still finds
  `keyframes.ts`.
- **To the agent**, after the brief, for the terms the brief does not name
  yet, marked as a reading of the person's words that the code's own name
  overrides. A synthesized brief gets none: its writer had the reading and
  kept what the code confirmed.

The lexicon cannot know every field or every way of saying a thing. Every
writer that is a model (the lead, the voice models, society agents, the
synthesizer and the voice composer) is therefore also told to name the thing
by the term of the person's field next to their words, whatever the field,
where the term surely fits (`FIELD_TERMS` in `dodaios/core/agent_brief.py`).
That rule does not follow the switch below; it is part of how a brief is
written.

`python -m dodaios.briefs.field_terms "what was said"` shows the reading of a
request; `python scripts/field_terms_report.py` shows it for every case in
`tests/fixtures/field_terms`, before and after, with the accuracy over all
of them.

## Before the brief leaves

By default a first coding assignment can come back with one pre-start
question. A conflict with an active decision takes precedence. Other triggers
include edits to sensitive paths (authentication, configuration, security,
CI or schemas), a short vague change across three or more modules, an
unresolved choice between a patch and a refactor, or a request with no
discernible intent. The lead chat shows one question with the relevant
paths or conflicting rule. A clear, low-risk assignment goes straight through.

The structural check also covers these cases:

- a path that does not exist in the project (and names the nearest real one);
- a reference into a conversation the agent cannot see;
- a git limit the person did not ask for, a "change nothing" on a request for a
  change, or a change ordered when they asked for an analysis only.

Style observations (numbered procedures, wording, missing or generic
done-when lines, capital-letter rules, unlabelled guesses, non-English prose,
missing starting points) are recorded passively as notes in `briefs.db` and
never reject or bounce a brief back.

A brief with a structural or scope hazard goes back to its writer **once**, with
what to fix and the brief kit. Nothing was created or started. The matching
revision passes this check even if concerns remain. The receipt can still name them. Concurrent assignments
with distinct target paths can each get their own question. A warning never
supersedes a recorded decision. The independent [parallel order
check](coding-run-verification.md#parallel-orders) can still refuse a
conflicting delivery in a shared checkout.

A create ordered in a live call is the exception for one fault. When the only
finding is a missing "done", the app adds an acceptance check built from the
task's first line and the project checks, and sends the brief again within
the same spoken request (`dodaios/live/brief_retry.py`). If the person has
said something new in the meantime, nothing starts. If the corrected brief is
rejected again, no agent starts and the call reports why.

A follow-up into a thread that already works on an order is held to fewer
rules: it may point back into that thread and needs no "done" of its own.

The composer for spoken instructions writes on a voice turn's clock and types
into a pane the person is looking at. Its brief is checked on its wording and
recorded, and never sent back.

## What the agent receives

The assignment stays intact. A thin order can receive optional technical
advice and a concrete check separate from its acceptance ticket.

- **The order of its parts** follows the receiving model: outcome first for
  most, long context first and the task last where the vendor says so.
- **The terms of their field** for what they described, when the brief does
  not name them yet (see above).
- **The person's own words** are added verbatim after the brief, so the agent
  can see what was really said. A long message that covers more than one
  order is not added. Their head says the words were said to the assistant and
  that an agent they ask for is the one reading them: read as an order, "send
  an agent to ..." made agents start agents of their own (3 of 7 real runs;
  0 of 8 with the head).
- **One closing line** where the receiving model's guide asks for it.
- **The effort** is picked from the size of the job when none was named: a
  small, well-specified change runs lower, hard or open-ended work higher. It
  never goes above `high`; the top levels are the person's to ask for. The
  model is never switched.

The thread shows the brief as it was written.

### Standing rules

What holds for every order is not written into each brief. A coding agent that
Dodaios starts gets it once. The agent should work without waiting for a
person. The order sets the scope, a step is done and not announced, a claim rests on a result from this
run, and the report leads with the outcome. It ends on the case that keeps the
rules true: someone who writes in the thread is present and gets a direct
answer.

A thread opened by the assistant has the rules in its system prompt where the
CLI has one, and in front of the first message of each conversation where it
has none. A thread or pane the person opened gets them with the first order
Dodaios sends into it.

## While the agent works

The lead chat can show repeated command failures, edits outside the brief
or a repeated tool loop while the delegated turn is running. See
[live supervision](coding-run-verification.md#live-supervision-and-chat-receipts)
for the event thresholds, pause and steer controls, automatic corrections
and final handoff.

An agent's question goes to the one who handed the work over first. The
assistant sees the question with its options and may answer it when the
person's own words, a decision they made or the repository settles it. It says
in its reply what it answered. Otherwise the question goes to the person.
Approvals and plan decisions are never answered for them.

The agent asks through its own question tool: its standing rules say so, and a
brief says only what to ask and when. The assistant answers with
`workspace-orchestrate`, action `respond`. An agent that asks in its reply
instead ends its turn; the answer is then an ordinary follow-up message, and
the order's done-when points stay with the thread (see below).

An answer the assistant gives is on record as its own (source `delegator`).
The agent reads that Dodaios answered on the person's behalf, so its report
never says the person chose it, and the settled card in the thread says
"Nova answered this for you". A question asked mid-turn (Claude Code's
question tool) is answered under the job that asked, since the same turn goes
on; one asked at the end of a turn starts a new turn, followed as a new job
with the same order.

## When the agent reports

Each done-when point of the order is held against what the run left behind:

| Point | Evidence |
|---|---|
| A command | Whether the agent ran it in this turn, and how the last run ended. |
| A test | The last test command of the turn. |
| A report ("report the cause") | That a report was delivered. What it says is for its reader. |
| A file | Whether it exists in the folder. |
| Merged or shipped | The state of the pull request the agent named; else whether the turn's commits are on the default branch. |
| Something visible | Left open: only a look can confirm it. The check names the picture the report points at. |

A point comes back *confirmed*, *contradicted* or *open*. The result travels
with the agent's report to the assistant and outranks the report; the
assistant sends what is contradicted back to the same agent before it calls the
work done. `verify_delegate` answers from the same check.

How a command line is read:

- Only what the line runs counts. A check that is named in a commit message,
  in a file being written or in an `echo` did not run. The same check started
  another way (`uv run pytest`, another Python, more flags) is that check;
  another program started the same way (`python -m pip`) is not.
- A line of several commands ends with the last one's exit status. For a
  command in the middle of it (piped into `tail`, followed by an `ls`) what
  its output says decides: `9 passed`, `1 failed`. A silent output leaves the
  point open.
- A pass counts for the state the work ended in. When files were changed after
  the last run of a check and it was not run again, its point is open, and
  the check says how many changes followed.

A follow-up message that names no done-when points goes on with the thread's
last order that did: when its turn ends, that order's points are checked
against everything since the order began, and the check says so. Each turn
keeps its own end on record; a later turn of the thread never replaces it.

The check reads the thread's record of tool calls, the folder and, for a pull
request, GitHub. It runs nothing in the repository and asks no model. A CLI
that records no tool calls leaves its points open.

## The record

Every order is kept in `briefs.db` in the app's data folder: what the person
said, the brief as first written and as sent, what the check found, who
received it on which effort, how the run ended and how the done-when points
fared.

```
python -m dodaios.briefs.report                 # the last 30 days
python -m dodaios.briefs.report --since-days 7 --json
```

The report sets first drafts against outcomes, so a change to the rules can be
judged on real orders. A fixed set of dictated requests
(`tests/fixtures/brief_quality`) guards every such change: an old kind of
brief must still come back with the right findings, and a good one must pass.

## Switches

`[briefs]` in `dodaios.toml`; each part can be switched off on its own.

| Key | Default | What it does |
|---|---|---|
| `check` | `"revise"` | `revise`: a brief with a fault goes back once. `note`: checked and recorded, never sent back. `off`: skip the brief pipeline. Independent checkout and verification checks still apply. |
| `direct_mode` | `"auto"` | For direct coding chat choose `auto`, `local`, `research` or `off`. See [writer selection and data sharing](engineering-briefs.md#how-to-use-it). |
| `auto_effort` | `true` | Pick the effort from the job when none was named. |
| `standing_rules` | `true` | Give an agent the standing rules once. |
| `lead_answers_questions` | `true` | Let the assistant answer a coding thread's question. |
| `acceptance` | `true` | Check the done-when points when the agent reports. |
| `record` | `true` | Keep orders and outcomes in `briefs.db`. |
| `field_terms` | `true` | Read the field of work of a request and give the writer, the repository search and the agent that field's terms for what the person described. |

## What it does not do

- It does not judge whether a brief is *right*. The check finds shapes (a
  missing path, a procedure, capital letters); a brief can pass it and still
  describe the wrong problem.
- It does not check terminal panes after the fact: the done-when check covers
  chat threads, where the app has the agent's record of tool calls.
- The reference search can reuse an existing relevant test path from a
  confirmed delivery in this checkout. It cannot certify the current change
  from an earlier result or train a model from the chat history.
