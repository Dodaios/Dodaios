---
id: T09
title: "Watch a quiet Cloud relay"
layer: "app"
deps: ["T08", "T03"]
blocks: ["T10", "T16", "T19"]
acs: ["AC-11b", "AC-12c", "AC-16b"]
files_hint: ["dodaios/agent_chat/devin_watch.py", "dodaios/agent_chat/parked_work.py"]
owner: "Tech Lead"
estimate: "M"
context_budget: "M"
status: "done"
step: "COMMIT"
---

# T09 — Watch a quiet Cloud relay

## Place in the sequence

- **Blocked by:** T08, T03; **blocks:** T10, T16, T19. Tasks with overlapping file hints run in one serialized lane.

## Why (user story)

> **As a** person
> **I want** to send a task to Devin Cloud from a thread and follow its cloud session there
> **So that** long work runs on Cognition's machine and comes back as a pull request
>
> — `spec.md §4, US-03, verbatim` · full text: [spec.md](../spec.md)

This task delivers the watch a quiet cloud relay slice of that story.

## Inlined context

> Svc-->>UI: turn ends as still working, thread free
>
> — `sad.md §6, US-03, verbatim` · full text: [sad.md](../sad.md)

> - Probes against paid services spend real money: tests use fakes, and the manual acceptance run sends single turns.
>
> — `sad.md §2, paid probes, verbatim` · full text: [sad.md](../sad.md)

**Task boundary:** After ten quiet minutes free the turn while watching the relay, persist the link, and show may-still-work on reopen without waking Devin.

**Fallback:** when an inline is insufficient or disagrees with code, read the named source fully and follow it.

## Data delta

> `devin_thread_state`: session id, mode, cloud id/link/end, history choice/sequence, accepted git-check digest. `devin_folder_trust`: folder key and settings digest.
>
> — `data-model.md §Entities, devin_thread_state/devin_folder_trust, abridged` · full text: [data-model.md](../data-model.md)

## API contract

Internal — no new API surface.

## Acceptance criteria

### AC-11b

> **Given** the rule that a thread has at most one cloud session working at a time
> **When** a cloud session stays quiet for a long time (setting up its machine, a long build, asleep) or the turn that started it ended without a clear finish
> **Then** the thread does not report a failure for a session that is still working; after 10 minutes with no news from Devin the turn ends as "Devin Cloud still working" with its link and the thread is free again; the next message goes to that same cloud session instead of starting a second one, and a cloud session counts as gone only when Devin reports it ended or failed
>
> — `spec.md §5, AC-11b, verbatim` · full text: [spec.md](../spec.md)
### AC-12c

> **Given** a cloud session that passes an approval request to the thread while the person is away
> **When** nobody answers
> **Then** the cloud session waits without the approval, the thread shows that Devin Cloud is waiting for the person's approval, and answering later lets it continue
>
> — `spec.md §5, AC-12c, verbatim` · full text: [spec.md](../spec.md)
### AC-16b

> **Given** a turn on Devin Cloud in progress
> **When** Dodaios closes, crashes or the computer sleeps before the turn ends
> **Then** when the thread is next opened it says the cloud session may still be working, with its link, what the session did meanwhile is filled into the thread as soon as Dodaios can read it without waking the session, or else with the next message, and the next message goes to that same cloud session instead of starting another
>
> — `spec.md §5, AC-16b, verbatim` · full text: [spec.md](../spec.md)

## Checklist

- [x] Make the scoped change in `dodaios/agent_chat/devin_watch.py`, `dodaios/agent_chat/parked_work.py`.
- [x] Add fake-driven tests for AC-11b, AC-12c, AC-16b and inspect its negative branches.

## Edge cases

| Case | Observable result |
|---|---|
| Missing or stale prerequisite | No unapproved process, edit, cloud send or account charge starts; keep the thread draft. |
| Restart or retry | State comes from persisted records; do not infer a cloud session ended. |

## Definition of Done

- [x] The tests for AC-11b, AC-12c, AC-16b pass and the relevant screen states or API responses match their manifest.
- [x] Selected tests and repository gates pass with no new startup work, secret leak or locale gap.

## Deviation from ADR-0006, for the owner

A message sent while a relay is watched closes that relay without cancelling
anything and reloads the same cloud session, instead of sending the prompt into
the open relay mid-turn. AC-11b holds (same session, never a second one), and
answers the thread has not shown are filled in from the reload.
