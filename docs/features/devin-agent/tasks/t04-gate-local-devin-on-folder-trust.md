---
id: T04
title: "Gate local Devin on folder trust"
layer: "domain"
deps: ["T03"]
blocks: ["T05", "T12", "T14"]
acs: ["AC-12d", "AC-13"]
files_hint: ["dodaios/agent_chat/devin_gates.py", "dodaios/agent_chat/store.py"]
owner: "Tech Lead"
estimate: "M"
context_budget: "M"
status: "done"
step: "COMMIT"
---

# T04 — Gate local Devin on folder trust

## Place in the sequence

- **Blocked by:** T03; **blocks:** T05, T12, T14. Tasks with overlapping file hints run in one serialized lane.

## Why (user story)

> **As a** person
> **I want** Devin to ask me before it edits files or runs commands, unless I allowed it
> **So that** a task never changes more than I agreed to
>
> — `spec.md §4, US-04, verbatim` · full text: [spec.md](../spec.md)

This task delivers the gate local devin on folder trust slice of that story.

## Inlined context

> Svc-->>UI: folder trust question
>
> — `sad.md §6, US-02, verbatim` · full text: [sad.md](../sad.md)

> - Probes against paid services spend real money: tests use fakes, and the manual acceptance run sends single turns.
>
> — `sad.md §2, paid probes, verbatim` · full text: [sad.md](../sad.md)

**Task boundary:** Hash the current project Devin settings, compare folder trust before process spawn, and return a stale-settings refusal if the digest changes while a dialog is open.

**Fallback:** when an inline is insufficient or disagrees with code, read the named source fully and follow it.

## Data delta

> `devin_thread_state`: session id, mode, cloud id/link/end, history choice/sequence, accepted git-check digest. `devin_folder_trust`: folder key and settings digest.
>
> — `data-model.md §Entities, devin_thread_state/devin_folder_trust, abridged` · full text: [data-model.md](../data-model.md)

## API contract

Internal — no new API surface.

## Acceptance criteria

### AC-12d

> **Given** the rule that a project's own Devin settings run nothing the person did not accept
> **When** the person starts a turn on Devin in a project folder whose own Devin settings start tools or allow commands, and the folder is not trusted with those settings as they are now
> **Then** before Devin starts, the person is told that this folder brings its own Devin settings and is asked to trust the folder or cancel, cancelling starts nothing and holds for that turn only, a trust holds for that folder until its Devin settings change, and a change (after a pull or a checkout, say) asks again; Devin Cloud is not asked, because those settings act on Cognition's machine
>
> — `spec.md §5, AC-12d, verbatim` · full text: [spec.md](../spec.md)
### AC-13

> **Given** the rule that Devin, the local entry, works in the thread's project folder
> **When** a thread on Devin has no project folder, or its folder no longer exists
> **Then** no work starts and the person is asked to choose a folder
>
> — `spec.md §5, AC-13, verbatim` · full text: [spec.md](../spec.md)

## Checklist

- [x] Make the scoped change in `dodaios/agent_chat/devin_gates.py`, `dodaios/agent_chat/store.py`.
- [x] Add fake-driven tests for AC-12d, AC-13 and inspect its negative branches.

## Edge cases

| Case | Observable result |
|---|---|
| Missing or stale prerequisite | No unapproved process, edit, cloud send or account charge starts; keep the thread draft. |
| Restart or retry | State comes from persisted records; do not infer a cloud session ended. |

## Definition of Done

- [x] The tests for AC-12d, AC-13 pass and the relevant screen states or API responses match their manifest.
- [x] Selected tests and repository gates pass with no new startup work, secret leak or locale gap.
