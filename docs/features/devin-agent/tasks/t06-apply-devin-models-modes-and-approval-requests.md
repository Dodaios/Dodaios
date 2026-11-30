---
id: T06
title: "Apply Devin models, modes and approval requests"
layer: "app"
deps: ["T05", "T03"]
blocks: ["T11", "T14", "T19"]
acs: ["AC-06", "AC-12", "AC-12b", "AC-12c"]
files_hint: ["dodaios/agent_chat/permissions.py", "dodaios/agent_chat/runner_cli/devin.py", "dodaios/agent_runtimes/acp.py"]
owner: "Tech Lead"
estimate: "M"
context_budget: "M"
status: "in_progress"
step: "REVIEW"
---

# T06 — Apply Devin models, modes and approval requests

## Place in the sequence

- **Blocked by:** T05, T03; **blocks:** T11, T14, T19. Tasks with overlapping file hints run in one serialized lane.

## Why (user story)

> **As a** person
> **I want** Devin to ask me before it edits files or runs commands, unless I allowed it
> **So that** a task never changes more than I agreed to
>
> — `spec.md §4, US-04, verbatim` · full text: [spec.md](../spec.md)

This task delivers the apply devin models, modes and approval requests slice of that story.

## Inlined context

> Svc->>Ext: applies the mode from Devin's next action
>
> — `sad.md §6, US-04, verbatim` · full text: [sad.md](../sad.md)

> - Probes against paid services spend real money: tests use fakes, and the manual acceptance run sends single turns.
>
> — `sad.md §2, paid probes, verbatim` · full text: [sad.md](../sad.md)

**Task boundary:** Use models and modes offered by the account and ACP session; bridge every actionable permission to the existing approval card without auto-approval.

**Fallback:** when an inline is insufficient or disagrees with code, read the named source fully and follow it.

## Data delta

No DB changes.

## API contract

Internal — no new API surface.

## Acceptance criteria

### AC-06

> **Given** a person whose Devin account offers several models
> **When** the person opens the model choice on the Devin entry
> **Then** the models listed are the ones the account offers, the chosen one does the next turn, and a model the account no longer offers is replaced by Devin's default with a notice
>
> — `spec.md §5, AC-06, verbatim` · full text: [spec.md](../spec.md)
### AC-12

> **Given** a thread on Devin in Devin's Ask mode
> **When** Devin wants to edit a file or run a command
> **Then** the person sees what Devin wants to do and decides, a refused action is not done and Devin is told so, and nothing is approved for the person when they do not answer: the turn stays open while the request waits, Stop refuses it and ends the turn, and after a restart of Dodaios the request is gone, the turn shows as interrupted and nothing was approved
>
> — `spec.md §5, AC-12, verbatim` · full text: [spec.md](../spec.md)
### AC-12b

> **Given** a thread on Devin, or on Devin Cloud where Devin accepts a mode for its cloud sessions
> **When** the person picks one of the modes Devin offers (today Ask, Plan, Code, Smart, Bypass)
> **Then** each mode is explained in one line where it is picked, the mode applies from the next action Devin takes (also during a turn), the thread keeps one mode for both Devin entries and keeps it after a restart, a mode Devin stops offering falls back to Ask with a notice, and a thread that comes to Devin from another coding agent starts in Ask; where Devin Cloud does not accept a mode, its entry says that its approvals follow the account's cloud settings instead
>
> — `spec.md §5, AC-12b, verbatim` · full text: [spec.md](../spec.md)
### AC-12c

> **Given** a cloud session that passes an approval request to the thread while the person is away
> **When** nobody answers
> **Then** the cloud session waits without the approval, the thread shows that Devin Cloud is waiting for the person's approval, and answering later lets it continue
>
> — `spec.md §5, AC-12c, verbatim` · full text: [spec.md](../spec.md)

## Checklist

- [ ] Make the scoped change in `dodaios/agent_chat/permissions.py`, `dodaios/agent_chat/runner_cli/devin.py`, `dodaios/agent_runtimes/acp.py`.
- [ ] Add fake-driven tests for AC-06, AC-12, AC-12b, AC-12c and inspect its negative branches.

## Edge cases

| Case | Observable result |
|---|---|
| Missing or stale prerequisite | No unapproved process, edit, cloud send or account charge starts; keep the thread draft. |
| Restart or retry | State comes from persisted records; do not infer a cloud session ended. |

## Definition of Done

- [ ] The tests for AC-06, AC-12, AC-12b, AC-12c pass and the relevant screen states or API responses match their manifest.
- [ ] Selected tests and repository gates pass with no new startup work, secret leak or locale gap.

## Still open

- AC-06, first clause: listing the account's models in the picker before a session exists. ADR-0004 names `devin models list` for it; its output format has not been captured, so no parser was written. The turn already applies a picked model the session offers and falls back with a notice.
