---
id: T15
title: "Build folder trust and Cloud send dialogs"
layer: "ui"
deps: ["T12"]
blocks: ["T17"]
acs: ["AC-09", "AC-11c", "AC-12d", "AC-18b"]
files_hint: ["dodaios/ui/web/frontend/src/components/agentic/threads/DevinFolderTrustDialog.tsx", "dodaios/ui/web/frontend/src/components/agentic/threads/DevinCloudSendDialog.tsx"]
owner: "Tech Lead"
estimate: "M"
context_budget: "M"
status: "done"
step: "COMMIT"
---

# T15 — Build folder trust and Cloud send dialogs

## Place in the sequence

- **Blocked by:** T12; **blocks:** T17. Tasks with overlapping file hints run in one serialized lane.

## Why (user story)

> **As a** person
> **I want** to send a task to Devin Cloud from a thread and follow its cloud session there
> **So that** long work runs on Cognition's machine and comes back as a pull request
>
> — `spec.md §4, US-03, verbatim` · full text: [spec.md](../spec.md)

This task delivers the build folder trust and cloud send dialogs slice of that story.

## Inlined context

> Svc-->>UI: cloud send dialog listing what holds
>
> — `sad.md §6, US-03, verbatim` · full text: [sad.md](../sad.md)

> - Probes against paid services spend real money: tests use fakes, and the manual acceptance run sends single turns.
>
> — `sad.md §2, paid probes, verbatim` · full text: [sad.md](../sad.md)

> SCR-07: default, loading, empty, error, success; SCR-08: default, loading, empty, validation, error, success
>
> — `screens.md §Screens, SCR-07/SCR-08, abridged` · full text: [screens.md](../screens.md)

**Task boundary:** Block a send until the current settings and git check are accepted; show exact handoff contents only when verified.

**Fallback:** when an inline is insufficient or disagrees with code, read the named source fully and follow it.

## Data delta

No DB changes.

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
### AC-18b

> **Given** a thread whose last turn ran on Devin in a project folder with uncommitted changes, or on Devin Cloud
> **When** the person switches it between Devin and Devin Cloud
> **Then** Devin's own handoff is used only where its transfer behaviour has been verified for that direction and this session supports it; before any uncommitted changes or conversation go to Cognition's service the person sees what will be sent and confirms or cancels, and cancelling moves nothing; when handoff is unavailable or unverified, the person is told that only the conversation so far is sent, and uncommitted changes are not claimed to move automatically or pushed by Dodaios
>
> — `spec.md §5, AC-18b, verbatim` · full text: [spec.md](../spec.md)

## Checklist

- [x] Make the scoped change in `dodaios/ui/web/frontend/src/components/agentic/threads/DevinFolderTrustDialog.tsx`, `dodaios/ui/web/frontend/src/components/agentic/threads/DevinCloudSendDialog.tsx`.
- [x] Add fake-driven tests for AC-09, AC-11c, AC-12d, AC-18b and inspect its negative branches.

## Edge cases

| Case | Observable result |
|---|---|
| Missing or stale prerequisite | No unapproved process, edit, cloud send or account charge starts; keep the thread draft. |
| Restart or retry | State comes from persisted records; do not infer a cloud session ended. |

## Definition of Done

- [x] The tests for AC-09, AC-11c, AC-12d, AC-18b pass and the relevant screen states or API responses match their manifest.
- [x] Selected tests and repository gates pass with no new startup work, secret leak or locale gap.
