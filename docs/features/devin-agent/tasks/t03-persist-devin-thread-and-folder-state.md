---
id: T03
title: "Persist Devin thread and folder state"
layer: "migration"
deps: []
blocks: ["T04", "T06", "T07", "T09"]
acs: ["AC-11b", "AC-12b", "AC-16b"]
files_hint: ["docs/features/devin-agent/migrations/01_create_devin_thread_state.up.sql", "docs/features/devin-agent/migrations/02_create_devin_folder_trust.up.sql", "dodaios/agent_chat/store.py"]
owner: "Tech Lead"
estimate: "M"
context_budget: "M"
status: "done"
step: "COMMIT"
---

# T03 — Persist Devin thread and folder state

## Place in the sequence

- **Blocked by:** none; **blocks:** T04, T06, T07, T09. Tasks with overlapping file hints run in one serialized lane.

## Why (user story)

> **As a** person
> **I want** my next message, also after a restart or a switch of coding agent, to continue the same conversation
> **So that** I never repeat the context
>
> — `spec.md §4, US-06, verbatim` · full text: [spec.md](../spec.md)

This task delivers the persist devin thread and folder state slice of that story.

## Inlined context

> Svc->>Store: reads the thread's cloud state (watched session, history consent)
>
> — `sad.md §6, US-06, verbatim` · full text: [sad.md](../sad.md)

> - Probes against paid services spend real money: tests use fakes, and the manual acceptance run sends single turns.
>
> — `sad.md §2, paid probes, verbatim` · full text: [sad.md](../sad.md)

**Task boundary:** Promote the staged SQL into the chat store's inline schema, add typed accessors and session deletion, and open an old database safely.

**Fallback:** when an inline is insufficient or disagrees with code, read the named source fully and follow it.

## Data delta

> `devin_thread_state`: session id, mode, cloud id/link/end, history choice/sequence, accepted git-check digest. `devin_folder_trust`: folder key and settings digest.
>
> — `data-model.md §Entities, devin_thread_state/devin_folder_trust, abridged` · full text: [data-model.md](../data-model.md)

Promote staged `migrations/01_create_devin_thread_state.up/down.sql` and `02_create_devin_folder_trust.up/down.sql` into the inline chat-store schema.

## API contract

Internal — no new API surface.

## Acceptance criteria

### AC-11b

> **Given** the rule that a thread has at most one cloud session working at a time
> **When** a cloud session stays quiet for a long time (setting up its machine, a long build, asleep) or the turn that started it ended without a clear finish
> **Then** the thread does not report a failure for a session that is still working; after 10 minutes with no news from Devin the turn ends as "Devin Cloud still working" with its link and the thread is free again; the next message goes to that same cloud session instead of starting a second one, and a cloud session counts as gone only when Devin reports it ended or failed
>
> — `spec.md §5, AC-11b, verbatim` · full text: [spec.md](../spec.md)
### AC-12b

> **Given** a thread on Devin, or on Devin Cloud where Devin accepts a mode for its cloud sessions
> **When** the person picks one of the modes Devin offers (today Ask, Plan, Code, Smart, Bypass)
> **Then** each mode is explained in one line where it is picked, the mode applies from the next action Devin takes (also during a turn), the thread keeps one mode for both Devin entries and keeps it after a restart, a mode Devin stops offering falls back to Ask with a notice, and a thread that comes to Devin from another coding agent starts in Ask; where Devin Cloud does not accept a mode, its entry says that its approvals follow the account's cloud settings instead
>
> — `spec.md §5, AC-12b, verbatim` · full text: [spec.md](../spec.md)
### AC-16b

> **Given** a turn on Devin Cloud in progress
> **When** Dodaios closes, crashes or the computer sleeps before the turn ends
> **Then** when the thread is next opened it says the cloud session may still be working, with its link, what the session did meanwhile is filled into the thread as soon as Dodaios can read it without waking the session, or else with the next message, and the next message goes to that same cloud session instead of starting another
>
> — `spec.md §5, AC-16b, verbatim` · full text: [spec.md](../spec.md)

## Checklist

- [ ] Make the scoped change in `docs/features/devin-agent/migrations/01_create_devin_thread_state.up.sql`, `docs/features/devin-agent/migrations/02_create_devin_folder_trust.up.sql`, `dodaios/agent_chat/store.py`.
- [ ] Add fake-driven tests for AC-11b, AC-12b, AC-16b and inspect its negative branches.

## Edge cases

| Case | Observable result |
|---|---|
| Missing or stale prerequisite | No unapproved process, edit, cloud send or account charge starts; keep the thread draft. |
| Restart or retry | State comes from persisted records; do not infer a cloud session ended. |

## Definition of Done

- [ ] The tests for AC-11b, AC-12b, AC-16b pass and the relevant screen states or API responses match their manifest.
- [ ] Selected tests and repository gates pass with no new startup work, secret leak or locale gap.
