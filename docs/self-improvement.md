# Self-improvement

Dodaios changes its own behaviour while it is used: the values it retrieves
memories with, the lessons it keeps, its skills, how it briefs coding agents.
No model is trained. What improves is everything around the model.

This page describes the part that decides whether a change made the assistant
better. It is being built in steps (issue #1921); the last section says what
exists today.

## What "better" means

Version B of the assistant is better than version A when, on the same tasks
with the same model, B solves more and loses nothing noticeable in any domain.
Quality comes first. Between two versions that are equally good, the cheaper
one is better.

The number a person sees is the **learned advantage**: the assistant as it is
now against the assistant as it ships, in the same round, on the same tasks,
with the same model. A change of the model or of a coding CLI moves both sides
alike, so it cannot pass as learning.

- **Learned** is every change in the self-change registry that the person did
  not make: parameters, lessons, skills, policies.
- **As it ships** is the assistant with all of those counted as rolled back.
- **The same on both sides** is what the person said or wrote themselves:
  facts about them, their instructions, the persona, their contacts.

## Kernel and learners

```
 kernel (the assistant cannot change it)      learners (improvable)
 ───────────────────────────────────────      ───────────────────────────
 benchmark     tasks, splits, results          tuner      parameters
 gate          paired test, evidence           reflector  lessons
 registry      candidate, trial, live, undo,   skill reviser, brief shadow
               lock
 round cycle   idle time, budget               coding policy, meta level
```

The kernel is `dodaios/rsi/` and `dodaios/self_change/`. Both are core paths:
the registry refuses any self-change that touches them, and also one that
touches what the kernel reads its evidence through (`EVIDENCE_PATHS` in
`dodaios/self_change/surfaces.py`: the chat event store, the secret mask the
records are written through, the judge from another model family, the skill
replay, the seat that may be asked, the CI workflows, and all of
`dodaios/folio/`, which records and judges Folio's own work). A learner proposes; only the kernel decides.

No person approves anything. A change that the gate cannot measure stays a
candidate and is never applied. The person keeps three controls: stop, undo, and
lock ("Locks" below).

## The benchmark

A task is one thing to do together with the check that says whether it was
done (`dodaios/rsi/bench/model.py`). Tasks come from a seed suite that ships
with the app and from the person's own past work.

| Domain | The check | Needs a model |
| --- | --- | --- |
| `recall` | the right memory is among the first hits | no |
| `skill` | the right skill is picked, or none | no |
| `first_move` | the lead's first tool call for a request | one call |
| `action` | a whole turn reaches the same committing call | one turn |
| `answer` | a jury of other model families prefers it, blind | turn and jury |
| `brief` | the brief names what the merged change needed | a replay (two calls or more) |
| `coding` | the tests that were merged pass | a coding run |

### The seed suite

A new installation has no past work, CI needs a benchmark that depends on
nobody's data, and a published number must be one everybody can reproduce. The
seed suite is that: the memories of one invented person (150 of them) and 330
messages she might send (`dodaios/rsi/bench/seed/recall.json`). 60 messages
need no memory; 40 ask for the newer of an old and a new fact about the same
thing; 62 share more words with a sibling memory than with the right one.

```
python -m dodaios.rsi.bench
python -m dodaios.rsi.bench --set recall.turn_limit=3 --set recall.relative_floor=0.5
```

The command reads nothing from an installation and writes nothing; it builds
the invented person's memory in RAM, with its own clock, so the numbers are
the same on every machine and on every day. With `--set` it prints the paired
comparison against the shipped defaults per split.

The seed suite also holds 226 requests to the lead with the first move each
needs (`seed/first_move.json`): the routing eval's golden set
(`docs/lead-routing-evals.md`). The YAML files in `tests/fixtures/lead_routing/`
stay the one place a case is written; the packaged file is generated from them
(`python scripts/lead_routing_eval.py --write-seed`) and a test fails when the
two differ, because an installed app has no `tests/`. A request and its
translation share a group: 226 tasks in 168 groups, 106 practice, 53 select, 22
guard and 45 sealed.

The seed suite never decides anything about a real installation. A value
tuned on an invented person's memories says nothing about a real person's, so
a change to the live assistant needs evidence from that person's own tasks.

### How the recall domain scores

For each message the run asks the code a live turn uses which memories the
message brings up (`recall_for` in `dodaios/memory/vault/runtime.py`).

- A message with gold memories scores the share of them the model has in
  front of it. A gold memory shown behind an outdated one counts half.
- A message that needs no memory scores 1 when nothing is looked up for it,
  else 0. Without this, a recall that shows something to every message would
  score best.
- The cost of a task is the prompt it adds, in tokens (characters / 4).

### Tasks from your own memory and messages

What the assistant should be good at is this person, not an invented one. So
an installation builds its own recall tasks, in every learning round
(`dodaios/rsi/bench/own/`), on a copy of the memory taken in that round and
deleted when it ends:

- **Questions.** For a memory, a model writes two messages the person might
  send that need exactly that memory, in the person's own language and tone
  (a few real messages serve as examples of the style). Python then decides
  what is kept: the message must share a topic word with its memory, must not
  be the memory said again, must be short, and must not fit a sibling memory
  better.
- **Messages.** Real messages the person sent, each with the stored memories a
  generous search finds for it. A model says which of them the message needs,
  or none. It is asked twice, with the candidates in the opposite order, and a
  message becomes a task only when both answers agree. This is where the true
  mix comes from: most messages need no memory at all.

What is offered to the labeller is searched with the shipped values, never
with learned ones, so the tasks are not shaped by what they are meant to judge.

The memories and messages go to the provider the person's assistant already
answers on, on its subscription or a local model, and to no one else. Memories
marked sensitive are never sent. A key that bills per token is never used:
without a subscription or a local model no tasks are made and the rounds stay
quiet.

How many calls a round makes is the work's to decide (`night.tasks_wanted`).
Building goes on while the gate still lacks tasks: fewer than 30 in the select
split (too few to decide on a candidate), fewer than 15 in the guard split (too
few to check a change in effect), a select split whose error budget is spent
until it has grown, or a parameter whose last comparison showed no clear
difference on the tasks there are. It stops when the gate has enough, when
every memory and message was used, or when three batches in a row added no
task. Every call
asks the round's budget first ("What a round may spend"), on the plan the
assistant's seat bills. While that plan's usage cannot be read (a local model,
a CLI whose usage this build cannot read), the fixed caps of before hold: at
most eight calls a round, or 24 while there are fewer than 30 of the person's
own tasks in the select split, so the first decision comes in one or two
rounds.

Forgetting reaches the tasks: when a memory is forgotten or replaced, the next
round retires every task that names it, whose text says it, or that was made from
the message it was learned from, and erases the text, from the file's journal
too. That message makes no task later either.

On the maintainer's installation one run of three calls gave 24 question
tasks from 12 memories and 6 message tasks from 8 messages, 5 of which need no
memory; the two askings disagreed on the other 2, which were left out.

Five whole rounds on a copy of the maintainer's memory and messages
(2026-11-24, 27 model calls, eight per round before the ramp-up above existed):
the rounds built 197 tasks, 107 of them real messages that need no memory.
Nothing could be decided in the first two rounds (15 and 28 select tasks). In
round 3 the tuner proposed `recall.min_score` 0 -> 4 and the gate let it in
(as good on 44 tasks and 33 % cheaper); round 4 checked it again on 26 new
guard tasks, kept it, and let in 4 -> 8 the same way. Round 5 turned down
`recall.entity_boost` 1.5 -> 1.9 (no gain, 14 % dearer). On 36 sealed tasks the
mean went from 0.583 as shipped to 0.694, and the memories a message brings into
the prompt from 112 to 43 tokens on average. Both changes were let in as "as
good and cheaper". The gain of 11.1 points is NOT proven: its range was not
kept, and one as wide as on the 35 tasks of the next paragraph includes zero.

Five rounds on the maintainer's own installation (2026-11-25 to 11-29) agree on
the direction and not on the size. `recall.min_score` 0 -> 4 was let in on
54 tasks ("as good and 31 % cheaper") and has held on the 21 guard tasks since.
On 35 sealed tasks the difference is +14.3 points with a range from -5.5 to
+32.0, which includes zero: not certain. The memories per message went from 143
to 122 tokens there. 4 -> 8, let in on the copy, was turned down here as "no
clear difference". None of the five rounds added a recall task (30 in the
select split counted as enough), and rounds two to five each asked about another
value of the same parameter on the same 54 tasks. With the two decisions of the
first round that used 6 of the 12. Hence rule 6 below.

### Splits

Tasks that came from the same piece of work share a *group*, and a group falls
into exactly one of four splits by a hash of its key. The domain is not part of
the draw: the brief task and the coding task of one pull request are in the same
split, so nothing practised on one can be graded on the other.

| Split | Share | Used for | Read by |
| --- | --- | --- | --- |
| practice | 40 % | learners try candidates here | learners |
| select | 25 % | decides whether a candidate goes in | the gate |
| guard | 15 % | decides whether a live change stays | the gate |
| sealed | 20 % | only reported: the number the person sees | the report |

The draw is fixed in code and pinned by a test. Nothing re-draws it, so a task
a learner has seen can never become a task the assistant is graded on.

### Tasks from past coding work

The app does not have to wait for its own records to have tasks with a known
answer. The coding CLIs keep a record of every session on the person's
machine, and the repository keeps every merged pull request
(`dodaios/rsi/bench/past_work/`). Joined, they say what was asked and what the
right result was, for work that already happened:

- a `brief` task: given the person's request and the repository as it was, does
  a brief name the files the merged change touched, its tests, and what the
  person had to say afterwards?
- a `coding` task: given the same request and state, do the tests that were
  merged with the work pass? Only for a change that brought tests and code.

Both tasks of one pull request share a group. What a task is given never holds
the merged commit or its paths.

Which words asked for which pull request is decided by a strict rule, because
a guess would grade the assistant against the wrong answer. The first pull
request of a session takes the first thing the person said that is long enough
to be a request; what they said after it is what they had to add. A later pull
request counts only when the person said exactly one thing since the previous
one. A pull request the rule cannot place is left out and counted with its
reason, as is one that was not merged, was reverted, changed no file, or whose
request holds credential-shaped text. A session that opens with a brief the app itself sent
gives only the coding task. No model is called and nothing leaves the machine.

```
python -m dodaios.rsi.bench.past_work --repo .
```

prints how many tasks each split gets and what was left out, without any
request text. With `--store` it puts the tasks into `bench.db` instead
(`past_work/intake.py`). A CLI deletes a session record after some weeks, so
the tasks are stored when they are found, and a stored task stays when its
record is gone. It is retired only for a reason the repository gives: its pull
request was reverted, or its commit left the default branch.

The repository is read in two steps: one walk over the subjects of the default
branch, then the paths and line counts of only the pull requests that are
asked about.

Every round does this intake first (`night._past_work`), before its records
are gone. The repositories are the ones the recorded sessions ran in, one per
repository however many worktrees it has (`intake.session_folders`). It calls
no model; a record or clone that cannot be read is logged and costs nothing
else of the round. The round's report says how many tasks it stored. Measured
on 2026-11-23 on the maintainer's machine: 154 sessions in 2 repositories, 261
tasks stored in 48 seconds the first round, 31 seconds on later rounds with
nothing new. The `brief` tasks are measured by the brief replay (see "Replaying
a lead turn up to its brief"); no runner is registered for `coding` yet, so those
tasks are kept, not measured.

Measured on 2026-11-23 on the maintainer's machine: 151 sessions had opened
235 pull requests; 133 pieces of work became 133 brief and 117 coding tasks,
in 20 seconds. In a hand check of 22 of them, every request asked for the
change that was merged.

Readers exist for two CLIs (`claude`, `codex`); another one is a function that
gives the same shape. A sub-agent's own record is not read, and a brief from
before the app logged its briefs cannot be told from the person's words.

### How the brief domain scores

A brief is scored on the files it names against the change that was merged
for the request (`dodaios/rsi/bench/brief.py`):

- **found**: the share of the change, in lines, that lies in files the brief
  names;
- **astray**: of the paths the brief names, the share the change did not touch.

The score is the balance of the two (the harmonic mean of found and
1 - astray). A brief that names the one file most of the work was in scores
well, one that lists every file in sight does not, and one that names no file
scores 0. A file is named by its path, by its file name where that name tells
files apart, or, for Python, by its dotted module, also with the clone's own
folder in front. The check's own cost is the brief's length in tokens; a
replayed task costs the lead's message and the brief (see below).

Not scored yet: whether the brief already said what the person had to add
afterwards; that needs a judge. Applied to the opening words of the mined
sessions as they stand (2026-11-23): a typed request scores 0, as it should,
and the eight openings that were briefs themselves average 0.08. That is where
the briefs of the past stood on this measure. The brief the lead writes today
comes from a replay (next section).

### Replaying a lead turn up to its brief

A brief task gives the lead a request the person once typed into a coding
agent, and asks what brief the lead writes for it today
(`dodaios/rsi/bench/brief_replay.py`, `brief_world.py`).

**What the lead does first.** Before this runner was built, eleven real
replays on the lead's plan answered that (2026-11-24, the lead on Claude Code,
its recorded system prompt and the routing eval's tool list). With the app's
tools in reach the lead never wrote the brief at once: its first move was
`delegate` with `options.prepare` (the brief kit) in all three such replays,
as in the two recorded live turns that handed coding work over. In five more
replays the replay's tool server had failed to start (a setup fault of the
trial, since fixed: see below); without its tools the lead said the connection
to the app was gone and searched the repository with the CLI's own `Grep` and
`Read`. The last three replays ran the runner as it is now: each asked for the
kit, got it, and handed the work over (two model calls, 17 to 20 seconds; one
read three files first, five calls). Their briefs scored 0, 0 and 0.18.

**The task's form.** So a replay answers the calls by which the lead reads
the repository, and nothing else:

- the brief kit, once: built by the app's own code for the lead's own wording,
  from the repository as it was when the work started (`base`), and rendered
  as the app's tool server renders it. It writes nothing: the glossary's use
  counters stay as they are;
- the app's read-only folder tools (`Read`, `Grep`, `Glob`, `Ls`), answered at
  that commit as the tools answer on a checkout of it (the same messages,
  limits and walk order, pinned by a test against the tools themselves): a path
  in the person's clone is read at the same place in the commit, a path outside
  the repository is not answered;
- at most four answered calls in all.

The first call that is not answered is the move. A hand-off (`delegate`) is
the brief; its task, context and done-when are scored. A text answer or a
question on the card is no brief: score 0, and it costs as much as a long
brief (2,000 tokens besides the message), so not handing over never looks
cheaper than handing over. Anything else (the shell, the person's memory, a
look outside the repository, the kit asked for again, a fifth look) is void
with what it was.

**The repository as it was, read in place.** Nothing is checked out and no
file is written (`dodaios/rsi/bench/at_commit.py`). The commit is read from the
person's clone's own git objects: the paths and sizes from `git ls-tree`, a
file's text from one `git cat-file --batch` process, a search from
`git grep <commit>`. Every git process runs without a lock, and the clone's
working tree, index, branches and worktrees stay as they are.
The brief kit reads through the same seam the app uses (`repo_facts.RepoFiles`:
in the app the folder on disk, here the commit), so it builds the same starting
points and checks it would build on a checkout of that commit. What differs
from a checkout: only the files the commit tracks exist (no ignored or
untracked files, no `.git`), and a `Grep` first asks `git grep -P` which files
can match before the tool's own expression runs on them.

The first version moved one scratch checkout to each task's commit. Between two
tasks of a comparison in the gate's shuffled order that rewrote 52 to 2,391
files (measured on 34 tasks of this repository's own history, the pull requests
merged 2026-11-02 to 2026-11-24), and a comparison measures every task twice:
52,871 to 92,678 files written per comparison, each scanned by the virus
scanner. The person's first real round (2026-11-24) saturated the disk and
stalled the app for up to 443 s. Running the tasks in commit order with both
arms per checkout would still have written about 12,000 (9,253 of them the first
checkout); reading in place writes none. A scratch folder an earlier version
left behind (`rsi/brief` in the data folder) is removed when the world is built.

A task whose repository is not on this machine, whose commit is not in the
clone, or whose request showed a picture is void with the reason, before
anything is spent.

**What the lead is given.** The input of one recorded lead turn, pinned in
`bench.db` while that row exists and the replays stay on the same CLI and model
(the lead's own, or the stand-in's below):
its system prompt, and its message with the person's words replaced by the
request and one fixed line, *"(Have a coding agent do this, in the repository
<id>, local folder <folder>.)"*. The standing lines are applied as the run's
overlay says. Both arms of every comparison get the same template and the same
line. The pin keeps a result reusable and a comparison the budget cut short
comparable on the next round; the newest turn changes with every message.

What the fixed line costs in fidelity: the person typed the request into a
coding agent, so it never reached the lead. The line says what that choice
said, that a coding agent is to do it and where. Without it the lead read
"fix this" as addressed to itself and went through the code the way an agent
would (a real replay read six files and was still reading). With it the lead
may look into the code a little less than it would for a request typed to it
openly; both arms lose the same.

**The replay's safety.** Every replay goes without the CLI's own writing
tools (`Edit`, `Write`, `MultiEdit`, `NotebookEdit`), those that leave something
behind (a schedule, a task list, a message) and shell, and without the person's
hooks, whatever they set for their own sessions (on the maintainer's machine that is
"bypass" with `Edit` and `Write` allowed, which would let the CLI run them
without asking). A first-move replay runs in the `dontAsk` mode: nothing it
asks for happens. A brief replay must let exactly the calls it answers through
the control protocol, which `dontAsk` would refuse without asking, so it runs in
the default mode, and also goes without the CLI's own reading tools: they would
read the person's clone as it is today, merged change included. Only a call of
the app's own server is ever answered; everything else stays refused and
unrun. The replay's tool server runs the replay's own code (`PYTHONPATH`), not
an installed copy of the app. The CLI and its tool server run at normal
priority ("A round stays light" says why).

**Cost and budget.** A task's cost is the lead's message and the brief, in
tokens: the line under test rides in every message, the brief is what the
agent then reads. A brief replay counts one call against the round's replay
limit, and one more for each call it answers (each makes the CLI ask the model
again). The limit is the one first_move uses: one `Budget` object serves both
worlds of a round (see "What a round may spend"). The budget is
asked before anything is read from the repository, so once the round has to
stop a task starts no git process either. A run the limit cuts in the middle
is void as cut by the budget, and the comparison carries on the next round.

**What it cannot see.** Whether the brief said what the person had to add
afterwards; whether the brief check that may send a brief back once would
have done so (the first brief is scored); a look-up that is not a folder tool
(the shell, the person's memory, the web); the conversation before the turn;
and everything after the hand-off: what the agent then did with the brief.

### How the first_move domain scores

The lead's first move decides the rest of its turn: answer in text, ask on the
question card, hand work to an agent, look something up. A first_move task is
one request and what that first move should be (`dodaios/rsi/bench/first_move.py`):

- the first tool call that is right, with the arguments it must carry, or no
  tool when the right move is to answer in text. The rules that match a move
  against this are the routing eval's; the eval reads them from the kernel, so
  the two cannot disagree;
- a short line of text before the first tool call, where a tool is right. The
  reply style asks for it, and `FIRST_LINE` asks for it beside every message.

A right move scores 1, a right move without the line before the tool 0.5, a
wrong one 0. The cost of a task is the message the lead got, in tokens: the
lines beside every message are part of it and stay in the conversation, while
the system prompt is the same on both sides of a comparison.

What it cannot see: anything after the first move (what the tool did, the
reply's shape and length, a brief's wording), and what the line before the
tool says (only that it came).

### Tasks from your own lead turns

A recorded lead turn (see "Lead turns on record") says what the lead was given
and what it did first. Whether that was right, only what the person did next
can say (`follow_up_kind` in `dodaios/evals/agent_score/signals.py`):

- **Corrected, then accepted.** The person's next message corrected the turn or
  asked again (within 30 minutes), the turn after that went through (it ended
  done and nothing corrected, repeated or undid it), and its first move differs.
  That later move is the truth for the earlier turn's input. Only these tasks
  can show a gain.
- **Accepted.** A turn that went through and was not corrected, repeated or
  undone. Its first move is what the person let stand: such a task can show that
  a change breaks something that worked, never that a change is better.

A corrected turn and the turn that got it right share a group, so they land in
the same split. Left out: a turn that carried a running task on, one still
too new to know, and one whose record does not say which tool it called (an
older row that kept the schema load `ToolSearch` instead of the call after it).
A task holds no words of the person's, only the row it replays and the tool of
the right move; when the row is gone (the chat was deleted, the row aged out),
the task is retired. Every round takes these in first (`bench/own/lead.py`). No
model is called for it.

### Replaying a lead turn

The runner (`dodaios/rsi/bench/lead_replay.py`) gives the lead's CLI what a turn
gave it, with the change under test applied. `lead_cli.py` starts Claude Code,
as described here; what differs on Codex follows below.

**The shell in a brief replay.** The lead often reaches for the app's shell
(`run_shell`) before it briefs: half of the recorded Claude Code turns began with
it. A brief replay never runs it. It answers with a fixed text
(`replay_tools.NO_SHELL`): the shell is not available here, read the repository
with Read, Ls, Glob and Grep. The answer counts as one of the replay's look-ups and
is paid for like one. Before 2026-12-07 a shell call ended the replay as void, so
the first real brief replay measured nothing; with the answer, the same task gave
the first counted brief score. Both arms of a comparison get the same answer, so a
pair stays fair; what the lead would have done with a real shell is not measured.

**A lead on a CLI without a replay, or with a full plan.** Replays exist for
Claude Code and Codex. When the lead runs on another CLI, or its own cannot be
used tonight (it fails a check, or a usage window of its plan is 80 % full), the
round replays on a stand-in: the CLI, model and effort of the newest recorded
turn on another CLI that has a replay, passes every check the lead's own would
(signed in to its plan, no key, its switches working) and has room in its plan
(`lead_world._candidates`, `_ready`). On 2026-12-07 the lead ran on Antigravity
and the Codex plan's week was 98 % used, so the round would have replayed
nothing until it reset; it now replays on Claude Code. Both arms of a
comparison run on it, so each pair stays on one model, and its results are kept
apart from those of other platforms (the platform is part of the arm). What is
learned this way applies to the lead on any CLI; that a change that helps on the
stand-in also helps there is not shown. The round's report names the stand-in
(`made.lead_replay`). Antigravity has no replay because its print mode loads
every MCP server of the person's own configuration, so a replay could not be
held to the app's tool server alone. Recorded turns of another CLI than the
replays run on are void ("recorded on ...").

- a task from the person's turns: the recorded system prompt and message, with
  the standing lines switched as the run's overlay says (`dodaios/rsi/lines.py`);
- a seed task: its request as the lead's message (`lead_message`, built under
  the run's overlay) on top of the lead's current system prompt.

The CLI starts with the lead's own flags (only the app's tool server; the
vendor's web, sub-agent and shell tools removed), the lead's model and effort,
one empty working folder for every replay and no session kept on disk. That
folder (`paths.replay_workspace_dir`) is next to the one the lead's own turns
start in, not in the data directory. A source install keeps its data inside the
app's checkout, and the CLI reads the rules (`AGENTS.md`, `CLAUDE.md`) of the
folders above it, which the lead never gets. The app's tool server is
replaced by `replay_tools.py`, which lists exactly the tools the lead's chat is
offered and answers every call with "not run". Every permission prompt is
denied. The stream is read with the live chat's own parser; at the first tool
call (a schema load is not one) or the end of a text answer, the CLI and what
it started are stopped.

What answers is fixed for a round: CLI and its version, model, effort and tool
list. It is part of the result's fingerprint, with the switches the domain
reads and nothing else that is learned, so an unchanged arm is never paid for
twice: a counted result of the same task content under the same arm, from the
last 14 days, is reused. The model the CLI says it ran is checked on every
call; a run on another model does not count, and two results that name
different models are no pair.

What a replay cannot see: the CLI's own conversation on a resumed turn (the
record names it, it is not part of the input), so a replay starts a fresh
conversation with the recorded system prompt and message.

Claude Code and Codex have a replay (`lead_world.CLIS`). On another lead CLI the
round replays on a stand-in (above); the domain's tasks wait only when none of
the newest 500 recorded turns ran on a CLI that has a replay. A task from a
recorded turn runs only on the CLI it was recorded on, which must be the one
the replays run on: the lead's own, or the stand-in.

#### On Codex

`dodaios/rsi/bench/lead_codex.py` starts `codex exec` with the flags that also
isolate the lead's own turn (`codex_identity_args`) and gives it the same tool
server as above. Codex asks nobody before a call, so the safeguards differ:

- **No command and no change.** Eight of Codex's features are off
  (`REPLAY_OFF`). Without `shell_tool` the model has no tool that runs a
  command. Its `apply_patch` tool stays, and the read-only sandbox with the
  approval policy `never` refuses every patch.
- **No sub-agent**, which would make model calls of its own. Switching
  `multi_agent` off was not enough: on `gpt-5.6-luna` one still started, and
  more model requests followed. `agents.max_depth=0` takes that tool away there.
  On the other nine models the tool stays and a start fails, because no session
  is kept.
- **The switches are checked, not trusted.** Codex stops before its first model
  request on a feature it does not know, and with `--strict-config` on a setting
  it does not know. But it can accept a switch and leave the feature on:
  codex-cli 0.172 does that with `unified_exec`. So each round first asks
  `codex features list` what is really off (`still_on`, no model call). If one
  switch does not work, there is no replay and the report says which one.
- **Only the plan pays.** Keys that could be billed per token are taken out of
  the environment. The login file must also say that only the plan can be
  billed (`codex_auth.only_bills_plan`). It is only read. Codex's own
  `forced_login_method` is not used, because a login that does not match may be
  signed out.
- **The move costs no second request.** Codex shows a call before its answer. If
  the answer came at once, Codex would ask the model again before it is stopped.
  So the tool server holds every call the replay does not answer
  (`replay_tools`, `--hold`). Against the stand-in below, a first move took one
  model request with the hold and two without, and a brief after the kit two
  instead of three. A model that looks through its tools in a script first, or
  tries a patch, still makes more than one request in a replay. The budget
  counts the replay as one call. While the plan's windows can be read, their
  20 % share stops the round before the next replay. While they cannot, only the
  40 replays a round and the 180 seconds a replay do.
- **The instructions are in the message.** Codex gets them only when a
  conversation is new. A turn recorded in a continued one does not hold them, so
  it is not replayed and gives no brief template. On 2026-11-30 that was two of
  the maintainer's five recorded Codex turns.

This was measured on 2026-11-30 with codex-cli 0.172.0 on Windows, against a
stand-in for the model API on 127.0.0.1, with an empty `CODEX_HOME` and no
account. Planted shell commands (four ways), patches (two ways) and sub-agent
starts (two ways) all failed on the ten models the maintainer's account offers
and on one Codex does not know, and no start made a model request of its own. On
`gpt-6-luna` and `gpt-6.2-astra` the replay itself found a first move, a text
answer and a brief after the kit. Other versions, models and systems were not
measured. There the checks above hold, and they ask about the switches only:
`--strict-config` refuses `agents.max_depth` when a version no longer knows it,
but nothing notices if it comes to mean something else.

**The first two live rounds with it** (2026-11-30, 20:56, and 2026-12-01, 16:55)
made three replays each, all for briefs. Each ended within seconds without a
move, and the stop after three failures ended the round's replays. The cause:
the app's data folder is `data` by default, relative to the app's own folder,
and the replay handed that relative path of the tool list to its tool server.
The CLI starts the server in the replay's folder. There the server found no
tool list and ended, and the CLI gave up ("required MCP servers failed to
initialize"). Every probe outside the app had named its files in full, so none
of them showed it: not the stand-in with the round's tool list, programs,
environment and folders, and not two real replays. The first round kept nothing
of what the CLI said. The second kept the CLI's error, and with a relative data
folder the stand-in then failed in the same words. A replay now makes every
path it hands on absolute (`Replay.__init__`), and a test starts the real tool
server from another folder than the one the paths were named in. A result
without a move holds the exit code and the CLI's error, cut in the middle so
that its end stays: the CLI names the cause last. The app's log gets only the
part before the first colon. Until this fix no replay had finished in a live
round.

That round could not read the plan's usage either, so the 80 % and 20 % limits
did not apply and only the fixed caps did. The usage endpoint answers in a shape
the app did not read, and the older reading it fell back to was too old.

What differs from the lead's own turn: the lead may have a shell, depending on
the chat's permission mode, and the model is told about the read-only sandbox.
Both arms of a comparison have the same limits, and a task whose right first
move is one of Codex's own tools cannot score. Codex's stream names no model, so
the check that the right model answered does nothing there.

### The jury for answers

Some answers have no test. For those the `answer` domain will ask a jury
(`dodaios/rsi/bench/jury.py`): it shows two answers to one request, the one a
replay wrote now and the one the person let stand, and asks which serves the
person better. The module is built and tested; no round calls it yet, and the
`answer` domain has no runner.

- **Who judges.** Two seats signed in on a subscription, from two different
  model companies (`COMPANIES`), neither of them the company of the lead being
  measured. A router or a local model is not a juror. The choice is
  deterministic (`pick`).
- **Both orders.** A juror reads each pair twice, with the answers swapped. It
  counts for one answer only when it names the same one both times; "same" or
  a contradiction counts 0. A missing or unreadable reply means the pair was
  not measured, never a tie. The pair's score is 0.5 + 0.5 × the mean of the
  verdicts.
- **Traps.** Before it is used, each juror takes an exam of up to 8 pairs with
  a known better answer, built without a model from the person's own accepted
  answers (`build_traps`): the bad answer is an accepted answer to another
  request, or a plain refusal. An exam needs at least 4 traps and an answer to
  every one; a full exam of 8 allows one miss, a shorter one none
  (`reliable`). An exam counts for one seat and one week.
- **What it cannot see.** The jury compares only against an answer the person
  let stand, so it can say "not worse than what you accepted", never "what you
  would have chosen". The traps show that a juror tells good from bad, not
  that it judges fine differences well.

The module imports no provider: the caller passes the function that asks a
seat. `ask_seat` in `dodaios/self_build/brain.py` asks exactly one seat.

### What a round may spend

A round makes as many model calls as its work needs: task building goes on
while the gate lacks tasks (see "Tasks from your own memory and messages"),
and replays go on while comparisons are open (a result is reused per arm, so
a finished comparison asks nothing). What it may make is fixed in
`dodaios/rsi/budget.py`, not in a setting, and asked before every single call
(one `Budget` per kind and round: one for task building, one shared by the
first_move and brief replays):

- only on a subscription or a local model, never a key billed per token. For
  the replays that means the plan of the CLI they run on (the lead's own, or
  the stand-in's when the lead's CLI has no replay): that CLI signed in to its
  plan, no API key in its environment (it would bill that key per token), not
  cooling down after a limit. Without that, no replay is built and the tasks wait;
- only while the person is away; a call is not started once they are back,
  nor once the backend lets go of the round (the app opens over the
  background service, or the backend stops);
- while the plan's usage windows can be read (`budget.plan_usage`, through
  `agent_usage`, at most once a minute; a reading counts only when it is live
  or at most 15 minutes old, because a snapshot that does not move could never
  stop a round): no call while any window is 80 % full, and no more than 20 %
  of a window spent in one round (`budget.BUDGET_SHARE`, measured from where
  the window stood at the round's first call);
- an older reading never says that there is room, but it can say that there is
  none: a window it shows at 80 % or more stops the round until that window
  resets;
- while they cannot be read: the fixed caps of before, 8 calls to build tasks
  (24 while too few tasks exist to decide on) and **40 replays**;
- after **three failed replays in a row** (`budget.MAX_FAILED`, both kinds
  counted together) no replay starts in that round. The tasks that are left
  wait for the next one, which then comes after two hours instead of twenty
  (see "The learning round"), and the report says why. A failed replay says
  nothing, may have been paid for, and can take up to 180 seconds;
- and never more than **200 calls of one kind** in a round
  (`budget.CEILING_CALLS`), whatever the plan says. This is a guard against a
  fault, not the limit in practice: the first decision on the person's own
  recall tasks needs about 120 tasks, 12 to 20 calls; a comparison of a
  candidate on 30 replayed tasks is 60 calls, and a round that checks a
  change, decides on one and measures the advantage makes about three. A
  usage reading that stays live but stops moving, or a model whose answers
  add nothing, still ends there at a known cost: 200 lead calls are about 2.5
  million input tokens, most of them read from the provider's cache, about
  what five long working sessions of the person send.

A lead call carries the lead's system prompt, about 50 000 characters (some
12 500 tokens), plus the CLI's own prompt and the tool list. A first_move
replay is one call; a brief replay one, and one more for each call it answers.

The round's report keeps, per budget, the calls, why it stopped, whether the
windows could be read, and the most of one window it used (`share`, in
percent points). The page shows that per round, and the newest round's in its
foot (`status.last_round` in `GET /api/self-improvement`).

A comparison the budget cuts short is not decided "no clear difference": its
results are kept, the next round measures the rest, and the error budget is
spent only when it is decided. A verdict that is already clear on the tasks
measured so far stands, because the interval holds at every look. The learned
advantage is measured only when something learned changes what a replay
gets; while nothing does, both sides are the same assistant and nothing is
spent.

### A run changes nothing

A benchmark run computes under an **overlay** (`dodaios/rsi/overlay.py`)
instead of the live state: other parameter values, all learned changes rolled
back (`FACTORY`), single changes rolled back, a fixed clock. While an overlay
is active the run is a replay and writes nothing into live stores. Code in the
run's own task finds the overlay by itself; a tool call that arrives through
the gateway in another task finds it by the run's session id.

### Which assistant did this

Every result names the state that produced it, as a **fingerprint**
(`dodaios/rsi/fingerprint.py`): app version, learned changes in effect, a hash
of the parameter values, model, seat and CLI version. Two runs are a pair only
when model, seat, CLI and app version agree.

## Lead turns on record

To measure a change to the lead (the assistant's own chat), a benchmark
replays a past turn: it gives the model exactly what it was given then, with
one thing changed, and compares the model's first move. A replay needs a
record of the original turn, and such records take months to collect. So the
app records the lead's turns from now on. The replay is the first_move domain's
runner (see "Replaying a lead turn").

**What the lead is given** comes from one function,
`runner_cli.lead_model_input`. It returns what the coding CLI gets for a lead
turn: the system prompt text as passed, the message text, the model, the
effort and the CLI. The message is the person's text with the lines that go
beside it (`dodaios_harness.lead_message`), the effort note in front, and, on a
resumed conversation, the catch-up block. Claude Code gets the identity as a
system-prompt file; the other CLIs get it inside the message, and every planner
takes that step from the same helper. A test pins the bytes of the message for
a set of inputs, so a change to what the lead is given is always a visible
change. The CLI's own system prompt and, on a resumed turn, the CLI's own
conversation are not part of it: a row names the conversation it continued.

**What is kept**, one row per lead turn, in `lead_turns.db` in the data
directory (`dodaios/rsi/lead_turns.py`, a kernel file with a schema version):

- the time, the chat session and turn ids, the CLI, the model and the effort;
- a hash of the tool list the chat was offered (names, descriptions, schemas);
- the system prompt text and the message text, exactly as passed, compressed;
- the conversation a resumed turn continued, whether the turn carried a running
  task on, and how many pictures went with the message (not the pictures);
- the first move: the first tool call's name and arguments, and whether a line
  of text came before it; or that the model answered in text only. A schema
  load (`ToolSearch`, which Claude Code needs before a deferred tool) is not the
  move; the call after it is.

Only lead turns are kept: the `jarvis` surface, not a slash command, not a
coding thread and not an agent's own chat. A turn that ended before the model
did anything is not kept. A row is never changed after it is written.

**For how long.** A row is kept for at most 90 days, and the file keeps at most
200 MB of stored text; when it is full, the oldest rows go first. A lead turn
takes about 25 KB, so this holds about 8,000 turns. Both limits are checked
each time a row is written and when the app first opens the file. Deleted text
is overwritten on disk, in the file and in its journal, not left in free space.

**Deleting.** When the person deletes a chat session, its rows are deleted too
(`AgentChatStore.delete_session` calls `lead_turns.forget_session`). Forgetting
a memory does not delete rows: a row holds the whole system prompt the lead
was given, not a list of the memories in it, and the memory's text can appear
there shortened or reworded. A row that holds a forgotten memory therefore
stays until its 90 days are over.

**Nothing leaves the machine.** The file is read only by the benchmark on this
computer. Nothing sends it, uploads it or adds it to a report.

**It never slows or breaks a turn.** The turn only notes what it saw. The row
is written by a background task, off the event loop, as soon as the first move
is known (the first tool call, or the end of a turn that answered in text).
Any failure is logged once and the row is skipped.

## Parameters

Behaviour that used to be a constant in the code is a **parameter**
(`dodaios/rsi/params/`): a name, the value the app ships with, and limits.
`params.get("recall.turn_limit")` stands where the constant was. The catalog
(`catalog.py`) is part of the kernel: a learner can move a value between its
limits and can never widen them. Each parameter names the benchmark domain
that can measure it; without one it stays at its default.

A learned value is a self-change of the surface `parameter`, written by the
registry into `params.db`, with a version, a diff and a byte-exact rollback.
`get` answers the overlay of a benchmark run first, then the learned value,
then the shipped default.

Today the memory recall reads thirteen parameters (how strongly a pinned or a
fresh memory is preferred, how many memories and lessons a message may bring
up, how many characters they may take, and how well a memory must match to be
shown at all). Their defaults are the constants the code had; the last one is
new and ships switched off (0), so nothing changes until a round proves a
value for it.

## Notes the assistant wrote for itself

The memory learner keeps two kinds of rule for the assistant. A lesson is the
person's correction in the person's words: an instruction. It applies at once,
nothing measures whether to obey it, and it is the same on both sides of every
comparison. A how-to is different: the assistant watched a tool fail and a
later call work, and wrote itself a note that rides in later prompts. That is
the assistant changing its own behaviour.

Each round every current how-to note gets an entry of the surface `lesson` in
the registry (`dodaios/rsi/adopt.py`). So it shows in the list of what the
assistant changed in itself, the person can take it back with one click (the
note is ended in the memory), and a run of the assistant as it ships does not
see it. The entry holds the memory's id and none of its words: a note the
person forgot leaves nothing behind. A how-to is not measured yet; the list
says so.

### A note's track in your requests

A how-to note is not measured, but the record says where it went. For each
note in effect the page shows in how many of the person's requests the lead had
it in front of it, how many of those went through, and the same share for the
requests of the same period it was not shown in (`dodaios/rsi/credit.py`). The
period starts when the note was written into the memory (it rode in prompts
from then on, before a night took it into the registry), or with the oldest
turn on record if that is later.

- **Shown.** The memory blocks of a recorded turn (`lead_turns.db`) carry no
  memory ids: a memory is one line, `- <text>`, a recalled one with
  ` (since <date>)` after it. The memory keeps a note's text on one line and
  never changes its words under the same id. So a turn showed a note when one
  line of its system prompt or message is exactly the note's line. A note that
  reached the model reworded or cut short is not counted.
- **Went through.** The turn ended done, no undo call followed, and the
  person's next message within 30 minutes did not correct it, ask the same
  again or ask to undo it (`follow_up_kind`; the first_move tasks use the same
  rule). A request still too new to know, a turn that carried a running task
  on, and a recorded turn the chat record holds no request for are not counted.
- **The minimum.** A share, and the count that went through, is given only on
  30 requests or more; below that the page says only how often the note was
  shown. 30 is the gate's own minimum (rule 1 in "The gate's answer"), and near
  the usual 85 % the 95 % range of a share on 30 requests is still about 13
  points either way (22 on 10).

This is what happened, not what caused it: a note comes up when a request is
about its subject, so the requests it was shown in are not like the others. The
page says so in one sentence, and nothing decides on it. It calls no model,
reads `lead_turns.db` and `agent_chat.db` at most every ten minutes, off the
event loop, and gives the page counts, never words. A note the person forgot
has no track. Other learned changes (parameters, standing lines) act on every
turn once they apply, so the same period has no turns without them to set
beside; they get no track.

On a copy of the maintainer's records (2026-11-24, the day recording began): 7
lead turns on record, 6 with a known outcome; the three how-to notes were shown
in 6, 6 and 3 of them. No share yet.

## How coding agents are steered

How Dodaios steers the coding runs it hands out is a coding policy per cell
(the area of the work, the model, the coding CLI and its version line). The
trainer changes it one measured step at a time, on the person's real requests
rather than on benchmark tasks (`docs/rsi-policy-selector.md`). A candidate
runs on half of the requests in its cell, the other half stays as it is, and
the selector's gate decides on the judged runs.

- **Holding.** A cell starts without holding: the lead's job ends with the
  agent's turn and nothing is sent back to the agent. Waiting for the checks
  and ordering fixes is the first thing tried there. It has to make clearly
  more runs pass (at least 10 points, within 125 % of the cost), or the cell
  stays as it was.
- **Steering.** In a cell that holds, fewer fix orders or a shorter wait for
  checks are tried, and kept only when they cost less and nothing else gets
  worse.
- **A line for the first brief.** When the same fix order keeps coming, one
  fixed sentence from the code goes into the first brief on trial.

Nothing waits for the person. Every policy the trainer put in place is in the
list of what the assistant changed in itself, with one plain sentence ("Waits
for the checks and asks for fixes, for <model> in <harness>"), the measurement
that let it in (pass rate of each half and the lower bound of the difference)
and Take back, which restores the exact policy from before. A candidate on
trial is listed among the candidates. The first run under a new policy that
weakened a check rolls the policy back by itself.

## The gate's answer

The gate compares two states on the same tasks and answers with **evidence**
(`dodaios/rsi/gate/evidence.py`): per domain the mean difference per task,
bounds that stay valid however often the gate looked, and the number of pairs.

| Verdict | Meaning | What the registry does |
| --- | --- | --- |
| `accept` | better where it claimed, nowhere clearly worse | applies it on trial |
| `reject` | worse, or a hard rule broken | never applies it |
| `undecided` | not enough tasks yet | keeps it a candidate |
| `unmeasured` | no check can tell | keeps it a candidate |

A change is applied only while the live state still has the fingerprint it was
measured against.

### The rules

They are fixed in `dodaios/rsi/gate/rules.py`. No learner and no setting
changes them.

**Letting a candidate in** is decided on the select tasks, comparing the
assistant as it is with the assistant plus the candidate:

1. Fewer than 30 tasks: nothing is decided, the candidate waits.
2. The whole interval is below zero: rejected, it is worse.
3. The whole interval is above zero: accepted. Quality comes first, so a clear
   gain may cost more, up to a cap per domain. The recall has no cap: each
   parameter's own limits already bound how long the prompt can get.
4. No clear gain, but at least 5 % cheaper and the lower bound above -0.05:
   accepted, it is as good and costs less.
5. No clear gain and more than 10 % more expensive: rejected.
6. Otherwise rejected as "no clear difference": every task of the split was
   used, and asking again without new tasks would only spend the error budget.
   So the tuner leaves that parameter alone, whatever the value, and the rounds
   build tasks, until the split holds a quarter more (at least five) than the
   comparison had (`MeasuredGate.unclear`). A larger move of the same parameter
   that today's tasks could tell apart waits with it. How soon that is depends
   on the person: on 2026-11-30 the maintainer's installation had 33 memories
   never asked about and 4 new usable messages left, about 21 messages a week,
   and needed 14 more select tasks, about 56 tasks over all splits.

Where a domain has tasks whose truth the person only accepted (first_move's
accepted turns), rule 3 rests on the other tasks alone, the ones whose right
answer is known: a candidate is "better" only there. Rules 1, 2 and 4 rest on
all tasks of the split, and the accepted ones alone must not get clearly worse.
"As good" needs many tasks: on 53 tasks a difference of exactly zero is bounded
only to about 10 points either way, and rule 4 needs 5, which takes about 120.

**Keeping a change** is decided on the guard tasks, comparing the assistant as
it is with the assistant without that change. It stays (a change on trial
becomes live) when it shows no harm. It is taken back when the whole interval
is below zero, or when it is negative on the guard tasks and no longer
positive on the select tasks measured again. Each round checks what is on
trial and the newest live changes, newest first.

### The error budget

Every decision on a split can be wrong by chance: at 5 %, one decision in
twenty lets in a change that is not better. A learner that keeps proposing
would in the end fit those very tasks. So the select tasks of a domain are a
budget of twelve decisions, each made at 5 % (`dodaios/rsi/gate/alpha.py`).
When it is used up, nothing more is decided there and no learner is asked to
propose, until new tasks arrive: when the split grew by a quarter, a new
budget opens. The old tasks stay in the split, so at least a fifth of its tasks
are ones the earlier candidates never met, not all of them.

What this bounds. A change is let in wrongly when it goes in as better and is
not, or as "as good" and is more than 5 points worse. Under two conditions,
the interval a rule rests on allows that with at most 5 %:

- the candidate was picked without any result of the select tasks;
- the tasks are independent of each other.

| Decisions | Wrongly let in on average, at most | With two intervals |
|---|---|---|
| one budget (12) | 0.6 | 1.2 |
| a split grows from 30 to 100 groups: 6 budgets (72) | 3.6 | 7.2 |
| from 30 to 1000 groups: 16 budgets (192) | 9.6 | 19.2 |

The right column is for a domain with tasks the person only accepted: there
"better" rests on one interval and "as good" on another. The numbers are the
worst case, in which no candidate is any good and every budget opens as early
as it can. They are averages, not a promise that none slips in, and they add
up: there is no limit over all budgets.

Neither condition holds strictly:

- Learners read practice tasks only. But earlier verdicts on the same select
  tasks decide which values are left out next and what a candidate is compared
  with, and old tasks stay in the split when a new budget opens. How much that
  adds is not worked out.
- A comparison counts each task by itself, also two tasks of one group (a
  corrected request and its correction, for example). On 2026-11-30 every
  group on the maintainer's installation held one task.

Every admitted change also has to hold on the guard tasks, which no candidate
was decided on, and it is checked there again in later rounds. That can take a
wrong one back. How often it does is not worked out.

The order in which a comparison walks its tasks follows the question alone
(the target and the version of the change), never the results. So the same
comparison can be repeated and gives the same answer.

### Whose tasks decide

An installation decides on tasks built from the person's own work. The seed
suite decides only in a sandbox. Without tasks of its own, an installation
measures nothing and applies nothing: candidates wait.

## The learning round

While the person is away the kernel runs one learning round
(`dodaios/rsi/night.py`). The code calls a round a "night" (`Night`,
`NightService`, the `nights` table); it has nothing to do with the time of
day, and nothing the person reads says "night":

1. It checks what is in effect: every change on trial and the newest live
   ones, each against the assistant without it. What no longer pays is taken
   back. After an app update everything learned is checked again.
2. The learners propose. Each gets practice tasks and nothing else.
3. The gate measures every candidate on tasks no learner saw.
4. It measures the learned advantage on the sealed tasks, also split into the
   parts of the area (`run.parts`; for recall: tasks where a memory is needed
   and tasks where none is), so the page can show where a difference lies. The
   parts are plain means; every decision rests on the whole.
5. It writes down what it did (`nights` and `series` in `bench.db`; schema step
   3 added the `parts` column, older points read as having none).

Before all of this a round copies the memory and builds new tasks from the
person's own memory and messages (see above), and erases tasks about memories
that are gone.

Nothing is announced: no notice, no sound, no voice. The backend looks once a
minute whether a round is due: the person must have been away for 15 minutes,
and there is at most one round in 20 hours, at any time of day. A look reads a
few small values; only when a round is due does it ask how long the person has been
away. With ten minutes between looks, as before 2026-12-07, a pause had to last
25 minutes to be sure of a round. One exception: a round whose replays were stopped
because they kept failing comes back after two hours, at most three times in a
row (`night.RETRY_S`, `night.MAX_RETRIES`). Such a round measured nothing, and
its cause may be gone by then (a CLI that was updating, a network that was
down) or fixed by the app's next version. After the third early round the
usual pause applies again, so a replay that never works costs a few failed
calls a day.

**A restart waits for a round.** An app that follows main restarts by itself
when new code is there. While a round runs it puts that restart off, for at
most three hours (`NightService.holds_restart`), so a round that hangs does not
keep the app on old code. A restart the person asks for does not wait. The
result of each task that asks a model is stored at once, not at the end of the
comparison, so a backend that ends during a round loses at most the replay in
flight.

**A round stays light.** The git processes that read the person's past work
into tasks run at low priority: below normal on Windows, under `nice` on Unix
(`process_utils.background_children`; the shared git helper honours it inside
a round and nowhere else). A replay does not. The replayed CLI, its tool
server, the two checks before it (the CLI's version and its switches) and the
git reads that answer the replay's look-ups run at normal priority. A replay
is a paid call with a time limit and needs little CPU itself, and at low
priority a busy machine gives it no time at all. Measured with the CPU at
100 %: on 2026-11-30 a Python that imports two modules took 1.3 seconds at
normal priority and was not done after 90 seconds below it. On 2026-12-01 the
CLI listed its switches in 1.4 seconds at normal priority and had not answered
after 150 seconds below it, so the check before a replay gave up after its 60
seconds and a round at that moment would have replayed nothing. Before each
heavy step (the
replay world, the memory copy and task building, every check, proposal,
decision and advantage measurement) the round asks whether it may go on. Once
the person is back (input again) or the backend lets go, it starts nothing
more: a replay and a task-building call are refused by the budget, and the
round writes its report with why it stopped. Such a round does not count as
done, so the next one starts as soon as the person is away again and reuses
every result already kept. What is not covered: the model calls that build
tasks go through the app's own provider, which starts its processes itself.

The backend is the desktop app while its window is open, and the windowless
background service while it is closed ([background-service.md](background-service.md)).
While the person has not stopped the loop, the learning is work that service
keeps: quitting the app hands it over, and the service stays for as long as
the computer runs. Both read and write the same `bench.db`, registry and
parameter files, so the page shows what the service did when the app opens
again. When the app opens over the service, a running round is halted
(`NightService.halt`): no model call starts, the call in flight is cut, and
the round writes its report without further calls, as when the person comes
back. The service waits for that at most 30 s; a round still running then
stops with it, writes no report, and runs again later.

Measuring the recall asks no model; building tasks does, and measuring the
first move and the briefs replays lead turns, each as often as the work needs
and within the round's budget (see "What a round may spend"): only while the
person is away, on the assistant's subscription or a local model, never a key
that bills per token, never above 80 % of a usage window and no more than
20 % of a window in one round, the fixed caps of before while the windows
cannot be read, and never more than 200 calls of one kind. The person's stop
(`Night.pause`) is kept in `bench.db` and survives a restart; while it is set
nothing is proposed, measured or changed, and pressed during a round it ends
the round. The registry asks for it, so a learner outside the rounds (the
trainer of the coding policies) changes nothing either. Anyone may stop the
loop; only the person at the window starts it again.

### The tuner

The first learner (`dodaios/learners/tuner.py`) needs no model. For every
parameter a domain measures it tries values 1, 2, 4 and 8 steps below and above
the value in effect, each alone, on the practice tasks, and proposes at most
one move per round: the one with the largest gain, or else the cheapest one
that scores no worse. It may be as greedy as it likes; the gate decides on
other tasks. It does not ask again for a value the gate turned down in the
last 30 days.

### The line learner

Every lead message carries standing lines (`dodaios_harness.message_lines`):
how much to think, the line before the first tool, the reply's shape, how to
brief an agent, where a question goes. Each costs tokens on every message and
stays in the conversation. The line learner (`dodaios/learners/lines.py`) tries
the message without one of them on at most 12 practice tasks and proposes the
drop that loses nothing there and is at least 5 % cheaper. The gate lets it in
only by its rules: as good and at least 5 % cheaper, or better.

It only ever offers a line the kernel lists as learnable (`dodaios/rsi/lines.py`):
one whose effect a benchmark sees, and only in the domain that sees it. Today
that is `FIRST_LINE`, switched by `lead.first_line` and measured by first_move,
and `BRIEF_LINE`, whose wording `lead.brief_line` picks and the brief domain
measures. `BRIEF_LINE` has three fixed wordings written in the code, never by a
model: as shipped (look the files up with the brief kit, then brief), the same
look-up asked for in fewer words, and no look-up asked for. They differ only in
the look-up, whose effect is the files a brief names and its length; the rest
of the line (the outcome first, a done the agent can check, the git default,
the real limits) is the same in all three, because no domain measures it. For
the same reason the line is never dropped whole. The learner tries each other
wording on the practice tasks and proposes the one that is clearly better, or
as good and at least 5 % cheaper. The reply's shape, how long the model works
and a question later in the turn are not seen by any domain, so a drop of
`REPLY_SHAPE_LINE`, `EFFORT_LINE` or `QUESTION_CARD_LINE` would pass a gate that
cannot see its harm; they have no switch. A dropped line is a self-change like every other: it shows in the list
of what the assistant changed in itself as one sentence, and one click puts it
back. While a first_move candidate waits for its measurement, nothing new is
proposed in that domain: every look costs calls.

### Try it

```
python -m dodaios.rsi.night --sandbox --nights 3
python -m dodaios.rsi.night --sandbox --plant recall.relative_floor=0.9 --nights 3
```

`--sandbox` builds a throwaway installation that decides on the seed suite and
prints what each round did. `--plant` puts a value in effect first, as if an
earlier round had learned it. With the shipped values the tuner's proposals
are turned down ("no clear difference on 84 tasks"): the seed suite is too
small to prove an effect of one or two points. With `--plant
recall.min_score=12`, a value that looks up almost nothing, the first round
lets in `recall.min_score = 8.0` as "better on 84 tasks" (+0.12, between +0.02
and +0.21), and the second round confirms it on the guard tasks. The step
after that (4.0, +0.11) is not proven on 84 tasks and stays out: a small suite
proves large effects only.

## Folio's own rules

Folio's choice of the next run, what it calls mastered and the goals it sets
itself read their thresholds from one policy (`dodaios/folio/policy.py`). Its
rule learner proposes one changed value a round through this registry (surface
`folio_policy`, author `folio-learner`), and its own gate decides on Folio's
decision log, not on the benchmark: the night's gate leaves these candidates
alone. On decisions drawn by lot, weighted as the decision log's replay weighs
them, a value is let in only when it is certainly ahead of the fixed rule and of
the rules in effect, and kept after its trial only when it is ahead of the fixed
rule and of the rules without it. Once kept it is judged every round by what it
adds, as this page's own gate keeps a change (`keep_verdict`): taken back when the
rules without it do clearly better, or when the gain it was let in for is gone
(worse on the half no learner sees, no better on the learner's own half); a check
that holds is recorded. Once a value of them
waits, is in effect or rests, the page shows a section "Folio's own rules": the
rules in effect against the fixed rule as counts, as the last learning round
measured them ("x of n decisions drawn by lot", "not certain yet" while the range
includes zero), then each value, the newest first, with undo and lock
(`folio_policy` in `GET /api/self-improvement`; while Folio is not running
`running` is false and only the values are listed; reading it replays nothing).
Folio's values are listed there only, never under "In effect". The gate, the
guardrail and the limits are in `policy.py`, a core path; the log, the record,
the lot (`choice.py`) and what a clean merge is (`capability.py`) are evidence
paths. Taking a value back also takes back, with the reason, any learned value
that then has no effect (`cascade()` of the handler, read by the registry after
every take-back), and the rules a value is judged against are exactly what taking
it back leaves. While the rules cannot be read at all, the page lists their values
under "In effect" like any other. The details: [folio.md](folio.md), "Folio
changes its own rules".

## Locks

The person has three controls over what the assistant learned: stop the loop,
undo a change, and lock. What the person locks, no learner changes.

**What can be locked.** A parameter (the standing-line switches are
parameters), the steering of a coding cell, and a value of Folio's own rules
(surface `folio_policy`). Nothing else. A note the
assistant wrote for itself (a lesson) cannot be locked: the memory changes
notes, outside the registry, so a lock there would promise what nothing
enforces. Skills and code have no learner that changes them by itself. A
request to lock any of these is refused with a plain message, and the page
shows no lock control for them.

**What a lock does.** While a target is locked:

- The value in effect stays exactly as it is, learned or as shipped.
- A proposal from anyone but the person is blocked with the reason "the person
  locked this". It is never a candidate, and it costs no check.
- A candidate that waited for its measurement is declined at once, with the
  same reason. Nothing waits for ever, and no model call is spent on it.
- A change that was let in earlier is neither confirmed nor taken back by a
  measurement. A change on trial stays on trial and in effect. A live change
  stays live. The round does not measure it: no task, no model call and no
  error budget is spent on it, and the other changes are still checked.
- Nothing that is not the person takes it back, whoever asks: the registry
  refuses the rollback.
- A trial on a locked target is not kept by anyone but the person. The keep,
  rollback and undo routes are also reachable through the app actions. A route
  tells the person at the window (the session cookie, or the browser's
  `Sec-Fetch-Site: same-origin`) from the assistant's in-process call, and gives the
  registry a different actor. The registry refuses a locked target to the second.
- A mirrored change (`note_external`) cannot move a locked change, and one
  without a `ref` is refused.

**What it does not do.** It does not stop the person. Undo works on a locked
change as it does today. The lock stays afterwards, so the value stays as
shipped until the person lifts the lock. A lock does not stop the memory from
changing notes, and it does not hold back a change of the shipped default
that comes with an app update.

**One lock per cell.** The steering of a coding cell has two targets: the
active policy (`<cell>#active`) and a candidate on trial (`<cell>#candidate`).
Both can change what the cell's runs do. So a lock is kept under the cell and
covers both. The person can point at either one. A trial that is already open
when the lock is set is frozen as it is: it stays on trial, and is neither
decided nor withdrawn until the person lifts the lock or undoes the change.
If the lock lands while the trainer is giving its verdict, the registry refuses
the proposals, and the trainer records no verdict and closes no claim.

A cell of a newer CLI version runs under the policy of the cell it follows until
it has its own. So a lock on a cell holds every later cell of the same chain
(same area, model and runner, a later version line): nothing proposes or changes
there while the earlier cell is locked. An earlier line, or another model, is
not held. When the earlier line gets another policy, a locked cell that ran under
it keeps the one it had, as its own.

**Where the check sits.** In the registry (`dodaios/self_change/registry.py`),
under its own lock, in `propose`, `admit`, `decline`, `settle` and every
rollback that is not the person's. A lock that is set after a measurement and
before `admit` still wins. The night and the trainer also look first, so they
do not waste work on a locked target. A learner that ignores locks still gets
nowhere.

**The measurement of the whole assistant.** The round also measures the
assistant as it is against the assistant as it ships (the curve on the page).
That is a report of the whole state, not a check of one change, and it decides
nothing. A locked change is part of the state the person chose to keep, so it
stays in it: leaving it out would measure another assistant and break the
curve. Nothing is measured for a locked change on its own.

**Who can lock.** Only the person. `lock` and `unlock` take the owner as the
actor and refuse every other. The two routes are
`POST /api/self-improvement/locks` and `POST /api/self-improvement/locks/remove`
(the target is in the body: a cell name has `|` and `#` in it). They are kept
out of the app-action catalog, so the assistant's `app_action` tool can neither
find nor run them. When the assistant invokes the CLI through its CLI tool
(`dodaios/clis/tool.py`, which sets `JARVIS_CLI_CALLER=assistant`),
`dodaios/cli_ctl/client.py` also refuses `/api/self-improvement/locks` and
`/api/self-improvement/locks/remove` before sending a request, and
`dodaios/cli_ctl/dynamic.py` omits them from generated `dodaios api` help (the
person's own terminal is unchanged; see [`docs/dodaios-cli.md`](dodaios-cli.md)).
No tool, skill or learner calls them. Each lock and unlock is
written to the audit log as an owner click. Neither sends a notice, a toast or
a sound. They send the existing "changed" event, so an open page refreshes.

**Where it is stored.** In `self_changes.db`, in the data folder, in a table
`locks` (`surface`, `target`, `set_ms`). It is not in the config and not in the
browser. The table has its own `CREATE TABLE IF NOT EXISTS`, so nothing is
migrated.

**Updates.**

- A newer app opens an older file and makes the table. A file from before locks
  has no locks.
- An older app opens a file with locks, ignores the table and works as before.
  It does not enforce the locks. The frozen state `v3` has locks, and
  `test_upgrade.py` runs the older app's schema on it.
- A lock follows a renamed parameter (`aliases`), in both directions.
- A lock on a parameter that no longer exists rests. It does no harm, the page
  lists it ("no longer exists here") so the person can lift it, and it works
  again if a version knows the parameter again.

**A damaged record.** If the table cannot be read, nobody can tell what was
locked. The app does not guess "unlocked". While the record cannot be read,
everything that could be locked counts as locked: no learner changes it, and
the app logs one warning for the change of state. The start is not stopped. The
person's undo still works. Locking and unlocking are refused with a plain message,
and the page offers no Lock button while it says so. Nothing is ever started afresh:
that would end the person's older locks without a word. A file that another
connection holds for a moment ("busy") is not damage: the read is tried again a
few times and counts as unreadable meanwhile. A missing table is made again once
when it is found missing. A row that names a target but has a bad time still locks
it (its time reads as 0): damage that leaves the target readable never opens it. A
row that names no target makes the whole record unreadable, because nobody can say
what it locked. A row for a surface this version does not know is ignored.

**Limits that can rest a lock's value.** An update can bring new limits for a
parameter. A locked learned value that lies outside them rests, like any learned
value, and the shipped default applies; the lock stays and holds that. An app from
before locks ignores the table and enforces nothing.

## Updates

The app is updated often, and nothing learned may be lost by an update.

- Everything learned is in the data directory, never in the program folder.
- `params.db`, `bench.db` and `lead_turns.db` carry a schema version that only
  moves forward (`dodaios/rsi/storage.py`). A newer app migrates an older file
  step by step, each step in one transaction, after putting a copy of the file
  aside. An older app that meets a newer file opens it read-only and pauses its
  writing.
- `self_changes.db`, `rsi.db` and `verification.db` carry no such version, so
  an older app does not notice a newer file. `self_changes.db` and
  `verification.db` grow by adding tables and columns (the person's locks are
  one such table, `locks`); `rsi.db` has one table that has not changed.
- A learned parameter value remembers the shipped default it was learned
  against. When an update changes that default, the value stays in effect and
  is measured again first. When a parameter is renamed, the value moves along
  (`aliases`). When a parameter is gone, or the value lies outside new limits,
  the entry rests without effect and without an error, and applies again as
  soon as a version knows it.
- A task keeps its id when its content is corrected; results belong to the
  content hash they were measured on, so only those go stale.
- The fingerprint holds the app version. After an update the assistant as it
  ships is measured again, and the curve marks the update. The first round
  after an update checks everything that was learned, not only the newest.

This is tested against frozen states: the files of a small made-up
installation as SQL text, and a manifest of what it had learned.

- `tests/fixtures/rsi/upgrade/v1/` is from the version that introduced the
  kernel: `params.db`, `self_changes.db` and `bench.db` (schema step 2).
- `v2/` has the parts of an area in `bench.db` (schema step 3), and `rsi.db`
  with a coding policy. The policy is written directly, not learned in a round.
- `v3/` has the table of the person's locks in `self_changes.db`: a lock on the
  cell of that policy, and one on a parameter no round touches.

`tests/unit/rsi/test_upgrade.py` opens every such folder with today's code and
requires that what was learned still applies, that every change and its
evidence are readable, that no task moved to another split, that a coding
policy keeps its text and its id, and that a round carries on from there and
can still take a change back to the exact earlier value. The frozen states do
not cover the memory with its how-to notes, `lead_turns.db` or
`verification.db`.

A change to the tables, columns or schema version of one of the four files
needs a new folder (`python -m tests.unit.rsi.upgrade_fixture v4` is the next
one). The same test fails until the newest folder matches what today's code
creates. A folder on main is never regenerated.

## What the app shows

The Self-improvement page (Workspace, after "Built for you";
`dodaios/ui/web/frontend/src/views/SelfImprovementView.tsx`) reads
`GET /api/self-improvement` (`dodaios/rsi/overview.py`; the shape is pinned in
`tests/unit/ui/web/test_self_improvement_routes.py`). Top to bottom:

- the state in words (running or stopped, the last round, when the next one
  may come) and one button: Stop, or Resume while stopped. The page speaks of
  learning rounds (German "Lernrunde"), never of nights, in every language;
- per measured area the learned advantage in points, with the two scores and
  the prompt cost behind it. A difference whose range includes zero is called
  "not certain yet", whatever its sign. With a shorter prompt it is called "as
  good as shipped" only when the range stays above the loss the gate allows
  (`NOT_WORSE`, 5 points);
- under an area, while the tuner leaves a parameter alone after an unclear
  comparison (`held` in the API): which ones, how many tasks can decide now and
  from how many the next comparison comes. Without it a stretch of rounds that
  change nothing reads as if the learning had stopped;
- the advantage round by round with its range, a mark where the app version
  changed, and a table of the same numbers;
- what is in effect, each change with the measurement that let it in and the
  one that checked it again, a one-click "Take back" and a "Lock" (or "Unlock"),
  with a small lock mark on a locked change; a change opens into a sheet with the
  stored reasons as they are;
- when there is a lock, a short list "Locked by you" with an Unlock for each. It
  also lists a lock whose change was undone, and one whose setting no longer
  exists. One sentence says what a lock means: the assistant will not change it
  and will not take it back by itself, and you still can. When the record of
  locks cannot be read, the page says that nothing that could be locked changes;
- the last rounds (three shown, the rest folded), each with what it did and
  what it spent ("Model calls: 62, about 4.3 % of a usage window", or "within
  the fixed limits" when the plan's usage could not be read), then what waits
  to be measured and what rests after an update, when there is any;
- at the foot, how it works: when a round runs (away 15 minutes, at most once
  in 20 hours, at any time of day, also while the window is closed), and the
  budget in plain words (as many calls as the work needs, never at 80 % of a
  window, at most 20 % of a window per round, the fixed limits without a
  usage reading, the ceiling), with what the newest round spent.

Until the person's own tasks exist it measures nothing, and the page says so
in two sentences instead of drawing anything. The page words everything from
its own strings (`locales/self_improvement/`); the only backend text it shows
as it is are the stored reasons, in the sheet. It repaints on
`SelfChangeChanged` and polls every five minutes for a round's new point.
There is no other control on purpose: the person stops, undoes or locks
(`POST /api/self-improvement/pause`, `POST /api/self-improvement/changes/{id}/undo`,
`POST /api/self-improvement/locks` and `POST /api/self-improvement/locks/remove`).

## What exists today

| Part | State |
| --- | --- |
| Shared shapes: overlay, fingerprint, task, split, result, evidence | built |
| Kernel storage with a schema version | built |
| Kernel and evidence paths refused by the registry | built |
| Parameters with limits, read by the memory recall; learned values survive updates | built |
| A recall that can be replayed without leaving a trace (no use count, no cache) | built |
| Tasks from past coding work (`brief`, `coding`), read from CLI records and merged pull requests | stored every round; `brief` measured by its replay, `coding` not yet |
| The brief domain's check: does a brief point at where the work turned out to be | built; the brief comes from the replay below |
| The paired test whose bounds stay valid at every look (`dodaios/rsi/sequential.py`) | built |
| `bench.db`, the seed suite, the recall domain, runs under overlays | built |
| The measured gate: rules, error budget, decisions on candidates and on changes in effect | built |
| The tuner, the round cycle, automatic rollback, the sandbox | built |
| Rounds while the window is closed: the background service keeps the learning; a hand-back halts a running round and waits for its report | built |
| Recall tasks from the person's own memory and messages, made in every round | built |
| The lead's model input as one function (`lead_model_input`), its message bytes pinned by a test | built |
| Lead turns on record (`lead_turns.db`): what the lead was given and its first move | built; replayed by the first_move domain |
| The page that shows it | built |
| The person's lock on a parameter or a coding cell: refused in the registry for every learner, kept in `self_changes.db`, survives updates, fails safe when its record is damaged | built |
| Holding learned per cell of coding work: put on trial where a cell does not hold, kept only if more runs pass | built |
| A mined line for the first brief goes on trial by itself; nothing waits for the owner | built |
| Coding policy changes in `GET /api/self-improvement`, with the measurement that let them in | built |
| The first_move domain's check, shared with the routing eval; its 226 seed tasks packaged and pinned to the YAML | built |
| first_move tasks from the person's lead turns: corrected-then-accepted (can show a gain), accepted (guards) | built; taken in every round |
| The replay of a lead turn on Claude Code or Codex: tools offered, none run, stopped at the first move; results reused per arm | built; in the two live rounds so far (Codex) every replay ended on a relative path of the tool list, fixed 2026-12-01; no replay has finished in a live round yet; a lead on another CLI is replayed on a stand-in (next row) |
| A lead on a CLI without a replay is replayed on the newest CLI that has one, with that turn's model and effort; the report names it | built 2026-12-02; transfer to the lead's own CLI not shown |
| The budget of a round: as many calls as the work needs, 20 % of a usage window, never above 80 %, the old caps (8/24 to build, 40 replays) without a usage reading, a ceiling of 200 calls of one kind, only on the plan, only while away | built |
| The line learner, and `FIRST_LINE` as the one learnable standing line | built |
| The brief replay: a mined request in the pinned lead input, the kit and the folder look-ups answered from the repository at the task's commit, the hand-off scored | built |
| One round's replay budget shared by first_move and brief | built |
| `BRIEF_LINE` learnable as one of three fixed wordings, measured by the brief domain | built |
| A brief replay asks in the default mode and has none of the CLI's own file or shell tools; only the app's own server is answered | built |
| A brief replay reads the repository at the task's commit from git's objects: nothing checked out, no file written | built |
| The intake's git processes at low priority, a replay at normal priority; a round stops starting heavy work when the person comes back, and carries on next time | built |
| A learned note's track in the person's requests: shown in how many, how many went through, beside the requests without it; a share from 30 on | built; observed, decides nothing |
| The track on the page: a phrase in the note's row, the sentence and its caveat in the note's sheet | built |
| Whether a brief said what the person had to add afterwards (a judge) | later |
| The jury for answers: two subscription seats of two other model companies, each pair read in both orders, traps that test each juror (`bench/jury.py`) | kernel module built 2026-12-01; no round calls it and the `answer` domain has no runner yet |
| Always-on recording of work, the other domains, lessons | later |
