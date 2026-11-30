---
id: T14
title: "Show local mode, model and folder controls"
layer: "ui"
deps: ["T06", "T04"]
blocks: ["T17"]
acs: ["AC-05", "AC-06", "AC-12b", "AC-13"]
files_hint: ["dodaios/ui/web/frontend/src/components/agentic/threads/ThreadComposer.tsx", "dodaios/ui/web/frontend/src/components/agentic/threads/ThreadPickers.tsx"]
owner: "Tech Lead"
estimate: "M"
context_budget: "M"
status: "in_progress"
step: "Folder guard and picker tests pass; desktop Dev preview pending"
---

# T14 — Show local mode, model and folder controls

## Place in the sequence

- **Blocked by:** T06, T04; **blocks:** T17. Tasks with overlapping file hints run in one serialized lane.

## Why (user story)

> **As a** person
> **I want** to send Devin a task in a thread and watch it work in my project folder
> **So that** its edits land in my files like the other coding agents' edits
>
> — `spec.md §4, US-02, verbatim` · full text: [spec.md](../spec.md)

This task delivers the show local mode, model and folder controls slice of that story.

## Inlined context

> User->>UI: sends a task on Devin with a mode and a model
>
> — `sad.md §6, US-02, verbatim` · full text: [sad.md](../sad.md)

> - Probes against paid services spend real money: tests use fakes, and the manual acceptance run sends single turns.
>
> — `sad.md §2, paid probes, verbatim` · full text: [sad.md](../sad.md)

> SCR-01: default, loading, empty, error, validation; SCR-10: default, loading, empty, error
>
> — `screens.md §Screens, SCR-01/SCR-10, abridged` · full text: [screens.md](../screens.md)

**Task boundary:** Reuse thread pickers and folder chooser; preserve the draft on a missing folder or sign-in and show model/mode fallback notices.

**Fallback:** when an inline is insufficient or disagrees with code, read the named source fully and follow it.

## Data delta

No DB changes.

## API contract

Internal — no new API surface.

## Acceptance criteria

### AC-05

> **Given** a person in a thread on Devin in a project folder, with permission to accept edits
> **When** the person sends a task
> **Then** Devin's answer and each step (files read and edited, commands run, its plan) appear in the thread while it works, the edits are in the project folder, and the turn ends when Devin finishes
>
> — `spec.md §5, AC-05, verbatim` · full text: [spec.md](../spec.md)
### AC-06

> **Given** a person whose Devin account offers several models
> **When** the person opens the model choice on the Devin entry
> **Then** the models listed are the ones the account offers, the chosen one does the next turn, and a model the account no longer offers is replaced by Devin's default with a notice
>
> — `spec.md §5, AC-06, verbatim` · full text: [spec.md](../spec.md)
### AC-12b

> **Given** a thread on Devin, or on Devin Cloud where Devin accepts a mode for its cloud sessions
> **When** the person picks one of the modes Devin offers (today Ask, Plan, Code, Smart, Bypass)
> **Then** each mode is explained in one line where it is picked, the mode applies from the next action Devin takes (also during a turn), the thread keeps one mode for both Devin entries and keeps it after a restart, a mode Devin stops offering falls back to Ask with a notice, and a thread that comes to Devin from another coding agent starts in Ask; where Devin Cloud does not accept a mode, its entry says that its approvals follow the account's cloud settings instead
>
> — `spec.md §5, AC-12b, verbatim` · full text: [spec.md](../spec.md)
### AC-13

> **Given** the rule that Devin, the local entry, works in the thread's project folder
> **When** a thread on Devin has no project folder, or its folder no longer exists
> **Then** no work starts and the person is asked to choose a folder
>
> — `spec.md §5, AC-13, verbatim` · full text: [spec.md](../spec.md)

## Checklist

- [ ] Make the scoped change in `dodaios/ui/web/frontend/src/components/agentic/threads/ThreadComposer.tsx`, `dodaios/ui/web/frontend/src/components/agentic/threads/ThreadPickers.tsx`.
- [ ] Add fake-driven tests for AC-05, AC-06, AC-12b, AC-13 and inspect its negative branches.

## Edge cases

| Case | Observable result |
|---|---|
| Missing or stale prerequisite | No unapproved process, edit, cloud send or account charge starts; keep the thread draft. |
| Restart or retry | State comes from persisted records; do not infer a cloud session ended. |

## Definition of Done

- [ ] The tests for AC-05, AC-06, AC-12b, AC-13 pass and the relevant screen states or API responses match their manifest.
- [ ] Selected tests and repository gates pass with no new startup work, secret leak or locale gap.
