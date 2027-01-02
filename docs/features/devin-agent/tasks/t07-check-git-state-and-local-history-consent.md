---
id: T07
title: "Check git state and local-history consent"
layer: "domain"
deps: ["T03"]
blocks: ["T08", "T12"]
acs: ["AC-09", "AC-11c"]
files_hint: ["dodaios/agent_chat/devin_gates.py", "dodaios/agentic_ide/git_local.py"]
owner: "Tech Lead"
estimate: "M"
context_budget: "M"
status: "done"
step: "COMMIT"
---

# T07 — Check git state and local-history consent

## Place in the sequence

- **Blocked by:** T03; **blocks:** T08, T12. Tasks with overlapping file hints run in one serialized lane.

## Why (user story)

> **As a** person
> **I want** to send a task to Devin Cloud from a thread and follow its cloud session there
> **So that** long work runs on Cognition's machine and comes back as a pull request
>
> — `spec.md §4, US-03, verbatim` · full text: [spec.md](../spec.md)

This task delivers the check git state and local-history consent slice of that story.

## Inlined context

> Svc->>Svc: read-only git checks of the folder
>
> — `sad.md §6, US-03, verbatim` · full text: [sad.md](../sad.md)

> - Probes against paid services spend real money: tests use fakes, and the manual acceptance run sends single turns.
>
> — `sad.md §2, paid probes, verbatim` · full text: [sad.md](../sad.md)

**Task boundary:** Read repository facts without side effects, hash the exact check, and enforce a separate send-or-omit decision for local thread history.

**Fallback:** when an inline is insufficient or disagrees with code, read the named source fully and follow it.

## Data delta

> `devin_thread_state`: session id, mode, cloud id/link/end, history choice/sequence, accepted git-check digest. `devin_folder_trust`: folder key and settings digest.
>
> — `data-model.md §Entities, devin_thread_state/devin_folder_trust, abridged` · full text: [data-model.md](../data-model.md)

## API contract

Internal — no new API surface.

## Acceptance criteria

### AC-09

> **Given** a thread on Devin Cloud whose project folder has changes that were never pushed (commits missing from the remote, uncommitted edits, new files that are not ignored, or a branch the remote does not have), no remote repository, or no project folder at all
> **When** the person sends a task that would start a new cloud session
> **Then** before any cloud session starts the person is told that Devin Cloud works only on what its repository holds (with no remote repository, that it will see none of this folder's files) and is asked to send the task anyway or cancel, cancelling starts nothing, and local changes are never sent on their own
>
> — `spec.md §5, AC-09, verbatim` · full text: [spec.md](../spec.md)
### AC-11c

> **Given** a thread whose earlier turns ran locally, on Devin or on another coding agent, and so may hold file contents or command output from the computer
> **When** the person sends its first task to Devin Cloud, or a later one after new local turns
> **Then** the person is told the conversation so far will be sent to Cognition's service and chooses to send it or start the cloud session without it, nothing from those turns leaves the computer before that choice, and the choice holds for that thread, so a new cloud session after a confirmed end or a lost conversation follows it without asking again until new local turns happen; when a cloud session is still alive and new local turns happened since, the person chooses to send those turns to it or only the new message
>
> — `spec.md §5, AC-11c, verbatim` · full text: [spec.md](../spec.md)

## Checklist

- [x] Make the scoped change in `dodaios/agent_chat/devin_gates.py`, `dodaios/agentic_ide/git_local.py`.
- [x] Add fake-driven tests for AC-09, AC-11c and inspect its negative branches.

## Edge cases

| Case | Observable result |
|---|---|
| Missing or stale prerequisite | No unapproved process, edit, cloud send or account charge starts; keep the thread draft. |
| Restart or retry | State comes from persisted records; do not infer a cloud session ended. |

## Definition of Done

- [x] The tests for AC-09, AC-11c pass and the relevant screen states or API responses match their manifest.
- [x] Selected tests and repository gates pass with no new startup work, secret leak or locale gap.
