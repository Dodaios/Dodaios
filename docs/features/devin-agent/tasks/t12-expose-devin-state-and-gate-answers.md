---
id: T12
title: "Expose Devin state and gate answers"
layer: "ports"
deps: ["T04", "T07", "T08"]
blocks: ["T15"]
acs: ["AC-09", "AC-11c", "AC-12d"]
files_hint: ["dodaios/ui/web/agent_chat_routes/devin.py", "dodaios/ui/web/agent_chat_routes/models.py"]
owner: "Tech Lead"
estimate: "M"
context_budget: "M"
status: "done"
step: "COMMIT"
---

# T12 — Expose Devin state and gate answers

## Place in the sequence

- **Blocked by:** T04, T07, T08; **blocks:** T15. Tasks with overlapping file hints run in one serialized lane.

## Why (user story)

> **As a** person
> **I want** to send a task to Devin Cloud from a thread and follow its cloud session there
> **So that** long work runs on Cognition's machine and comes back as a pull request
>
> — `spec.md §4, US-03, verbatim` · full text: [spec.md](../spec.md)

This task delivers the expose devin state and gate answers slice of that story.

## Inlined context

> Svc-->>UI: cloud send dialog listing what holds
>
> — `sad.md §6, US-03, verbatim` · full text: [sad.md](../sad.md)

> - Probes against paid services spend real money: tests use fakes, and the manual acceptance run sends single turns.
>
> — `sad.md §2, paid probes, verbatim` · full text: [sad.md](../sad.md)

**Task boundary:** Add read-only state and idempotent folder-trust and cloud-consent routes; recompute digests and reject stale answers with 409.

**Fallback:** when an inline is insufficient or disagrees with code, read the named source fully and follow it.

## Data delta

> `devin_thread_state`: session id, mode, cloud id/link/end, history choice/sequence, accepted git-check digest. `devin_folder_trust`: folder key and settings digest.
>
> — `data-model.md §Entities, devin_thread_state/devin_folder_trust, abridged` · full text: [data-model.md](../data-model.md)

## API contract

> `GET /sessions/{session_id}/devin` → state; `PUT .../folder-trust` → 200/409; `PUT .../cloud-consent` → 200/409. Both PUTs recheck the supplied digest; the message endpoint rechecks again.
>
> — `contracts/openapi.yaml, getDevinThreadState/trustDevinFolderSettings/recordDevinCloudConsent, abridged` · full text: [openapi.yaml](../contracts/openapi.yaml)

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
### AC-12d

> **Given** the rule that a project's own Devin settings run nothing the person did not accept
> **When** the person starts a turn on Devin in a project folder whose own Devin settings start tools or allow commands, and the folder is not trusted with those settings as they are now
> **Then** before Devin starts, the person is told that this folder brings its own Devin settings and is asked to trust the folder or cancel, cancelling starts nothing and holds for that turn only, a trust holds for that folder until its Devin settings change, and a change (after a pull or a checkout, say) asks again; Devin Cloud is not asked, because those settings act on Cognition's machine
>
> — `spec.md §5, AC-12d, verbatim` · full text: [spec.md](../spec.md)

## Checklist

- [x] Make the scoped change in `dodaios/ui/web/agent_chat_routes/devin.py`, `dodaios/ui/web/agent_chat_routes/models.py`.
- [x] Add fake-driven tests for AC-09, AC-11c, AC-12d and inspect its negative branches.

## Edge cases

| Case | Observable result |
|---|---|
| Missing or stale prerequisite | No unapproved process, edit, cloud send or account charge starts; keep the thread draft. |
| Restart or retry | State comes from persisted records; do not infer a cloud session ended. |

## Definition of Done

- [x] The tests for AC-09, AC-11c, AC-12d pass and the relevant screen states or API responses match their manifest.
- [x] Selected tests and repository gates pass with no new startup work, secret leak or locale gap.
