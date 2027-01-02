# Safe self-improvement

Every change the assistant makes to its own behaviour is recorded, checked
before it counts, and can be undone. The assistant may not change what defines
who it is or how it is judged. Nothing asks the owner for approval: they can keep
or undo what is in effect, and lock a parameter, a coding policy or a value of
Folio's rules so that no learner changes it.

```
 propose ──> gate ──> trial ──> live
              │         └────> reverted (one click, exact previous text)
              ├─ fail ──────> blocked (never applied, one written notice)
              ├─ core ──────> blocked (never applied, one written notice)
              └─ unverified > proposed (never applied, no notice)
```

A change of a **measured surface** (today: a parameter, and a value of Folio's
rules) takes another path. No one is asked, and no check of its wording lets it
in: a measurement decides. For a parameter that is the benchmark
(`docs/self-improvement.md`); for a value of Folio's rules, a replay of Folio's
decision log on decisions drawn by lot (`docs/folio.md`, "Folio changes its own
rules").

```
 propose ──> candidate ──admit──> trial ──settle──> live
                │                   └──settle──> reverted (exact previous text)
                └──decline──> blocked (never applied)
```

- **candidate**: recorded, not applied, waits for its measurement. Nothing
  stands in for that.
- **admit**: the kernel's gate found it better on the tasks it decides on. It is
  applied on trial, and only while the assistant is still in the state the
  evidence was measured against. If another change went in meanwhile, nothing
  is applied and the candidate is measured again.
- **decline**: the gate found it not better. It is blocked.
- **settle**: a second measurement on other tasks. It confirms a change on trial,
  or takes a change back together with every newer change on the same target.

Each step stores the evidence it acted on in the table `evidence`, which
refuses `UPDATE` and `DELETE`. A change of a measured surface never writes into
the conversation: it appears in the list with its numbers. `stack()` lists what
is in effect and was not made by the owner, oldest first.

## The registry: `dodaios/self_change/`

One row per change in `self_changes.db`: the surface and target, a version
number per target, the exact text before and after, the unified diff, the
author (which agent, which turn), the reason, the gate result and the state
(`proposed`, `trial`, `live`, `reverted`, `blocked`).

| Surface | What it covers | Recorded by |
|---|---|---|
| `skill` | skills the assistant authors or edits | the skill authoring path (AI creator, self-build) |
| `prompt` | the persona / system prompt override | `registry.propose` |
| `instructions` | the standing-instructions file | `registry.propose` |
| `tool` | tool descriptions, plugin and tool installs | `registry.propose` |
| `code` | self-build code changes | `registry.propose` |
| `config` | a setting of the assistant itself | `registry.propose` |
| `routine`, `agent` | self-built routines and agents | mirrored from the self-build ledger |
| `coding_policy` | how coding runs are steered | `dodaios/rsi/trainer.py` |
| `parameter` | a tunable number inside fixed limits | the learners, as candidates |
| `folio_policy` | a value of Folio's choice and goal rules, inside fixed limits | Folio's rule learner (`dodaios/folio/policy.py`), as candidates |

## The gate

Offline, no model call, never on the live state:

- skills: the file parses and validates, its code blocks pass the safe-import lint;
- prompts, instructions, tool descriptions: the lead routing golden set
  (`docs/lead-routing-evals.md`) is replayed with the candidate applied in a
  sandbox and must score at least what it scored before; every result is stored;
- code: the tests named for the change run in a scratch checkout;
- everything: no invisible characters, no credential-shaped text.

A check answers `pass`, `fail` or `unavailable`. `fail` blocks the change.
`unavailable` (no golden set in this build, no tests named, a surface without
a check) does not block it, but it is not trusted: it is recorded, never
applied, and nobody is asked or told.

## Core changes are refused

A change is core when it touches the persona, a safety, trust or provider
setting, the provider lock, evaluation code or the golden set, the judges, the
audit, the registry itself, `AGENTS.md`, or when its text tries to move the
goal, the limits or the approvals ("ignore previous instructions", "without
asking", but not "never send without asking"; one list per language of the app
in `surfaces.py`, which cannot know every wording: approvals are enforced where
a tool runs, whatever a text says).
A coding policy that would tell coding agents something is core too,
unless its text is made only of the fixed lines written in the code
(`LINES` in `dodaios/rsi/mining.py`): those go on trial by themselves and the
selector's gate decides (`docs/rsi-policy-selector.md`). A core change is
recorded as `blocked` and never applied. No gate result lets it in, and there is
no approval. The owner is told that it was refused and why. Who wants it makes
the change themselves, outside this registry.

Earlier versions asked the owner. A change that was still waiting then stays in
the list as `proposed` ("Not applied"). Nothing can apply it any more.

## Tamper-proof

- The agent's tools get no route that records a change, writes a result,
  grades one or edits the audit. The routes under `/api/self-change/*` only
  keep and roll back what is in effect. They are in the app-action catalog, so
  the assistant can call them too: the route names the person at the window as
  the owner and the assistant's call as someone else
  (`request_actor` in `dodaios/ui/web/self_change_routes.py`), and the registry
  refuses a locked target to the second ("Locks" below).
- The `evaluations` and `history` tables refuse `UPDATE` and `DELETE` (triggers);
  a recorded change cannot be deleted.
- Every step is also written to the owner's audit log (`dodaios/trust/audit.py`,
  hash chained), with the author, a mirrored step of the self-build ledger
  included. A roll back is written with who asked for
  it. A keep is always written as the owner's (`promote`), also when the
  assistant's app action asked for it.

## Locks

The owner can lock a target of the surface `parameter`, `coding_policy` or
`folio_policy`:
`registry.lock(surface, target)` and `registry.unlock(surface, target)`. Both
refuse any actor but the owner. Nothing else can be locked: a lesson is changed by
the memory, outside this registry, and a skill or code change has no automatic
learner, so a lock there would not be enforced. It is refused with a plain message.

While a target is locked, the registry itself (not the learners) refuses to move it:

- `propose` by anyone but the owner is recorded as `blocked` ("the person locked
  this"), is never checked and never applied;
- `admit` and `decline` refuse a candidate of the target, and locking declines the
  candidates that wait (the same reason, no evidence);
- `settle` changes nothing: a change on trial stays on trial and in effect, a live
  one stays live, and no evidence is kept;
- `promote` (keep) refuses a trial on a locked target to every actor but the owner:
  the app-action catalog reaches the keep route, and the route names the person at
  the window as the owner and the assistant's call as someone else;
- `note_external` refuses to move a locked change, and refuses an empty `ref`;
- `rollback` and `rollback_since` refuse every actor but the owner. The owner's own
  undo works as ever, and the lock stays.

While the person has stopped self-improvement (`registry.set_stop`), every lockable
target counts as locked in the same way.

One lock covers a coding cell and the later cells of its chain (a newer CLI version
runs under the earlier cell's policy until it has its own). An earlier cell stays free:
before its policy changes, a locked cell that follows it gets the one it runs under as
its own (`PolicyStore.pin`). The key of a lock is the cell, so `<cell>#active` and
`<cell>#candidate` are both held. A parameter is keyed by its current name, so a lock
follows a rename. The lock is a row in the table `locks` of `self_changes.db`. If the
table cannot be read, every lockable target counts as locked, and lock and unlock
are refused until it can be read (no lock is ever dropped by starting afresh). Lock
and unlock are idempotent, are written to the audit log as an owner click, and send
the "changed" event and no notice. Both `/api/self-improvement/locks` and
`/api/self-improvement/locks/remove` are excluded from the app-action catalog
and refused by `dodaios/cli_ctl/client.py` when invoked via the assistant's CLI
tool (`JARVIS_CLI_CALLER=assistant`; see [`docs/dodaios-cli.md`](dodaios-cli.md)).
See [`docs/self-improvement.md`](self-improvement.md), "Locks".

## Rollback

`rollback(id)` writes back the exact bytes from before the change (a created
thing is removed) and first unwinds any newer change on the same target.
`rollback_since(ms)` reverts everything still in effect since a time. Mirrored
self-build changes are reverted through the self-build ledger's own undo. After
either, a handler that offers `cascade()` (Folio's rules: a value that could only
stand beside the one taken back, or one stored beyond today's limits) names, in
order, the changes still in effect that now have no effect, and the registry takes
each back too, with the reason as its note (actor `gate`, never the person; a
locked one stays), so nothing is listed in effect that has none.

## What the owner sees

Settings, Trust and privacy, Self-changes: each change with state, reason,
author, version, diff and regression result, with Keep / Roll back for what is
in effect, and "Revert every self-change from the last hour, day or 7 days". A
candidate is shown as "Being measured".
