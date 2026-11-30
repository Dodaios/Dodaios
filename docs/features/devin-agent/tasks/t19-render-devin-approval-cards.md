---
id: T19
title: "Render Devin approval cards"
layer: "ui"
deps: ["T06", "T09"]
blocks: ["T17"]
acs: ["AC-12", "AC-12c"]
files_hint: ["dodaios/ui/web/frontend/src/components/agentchat/actionCard/ApprovalActionCard.tsx", "dodaios/ui/web/frontend/src/components/agentic/threads/ThreadTimeline.tsx"]
owner: "Tech Lead"
estimate: "M"
context_budget: "M"
status: "in_progress"
step: "Exact approval and Cloud waiting state tested; desktop Dev preview pending"
---

# T19 — Render Devin approval cards

## Place in the sequence

- **Blocked by:** T06, T09; **blocks:** T17. Tasks with overlapping file hints run in one serialized lane.

## Why (user story)

> **As a** person
> **I want** Devin to ask me before it edits files or runs commands, unless I allowed it
> **So that** a task never changes more than I agreed to
>
> — `spec.md §4, US-04, verbatim` · full text: [spec.md](../spec.md)

This task delivers the render devin approval cards slice of that story.

## Inlined context

> Svc-->>UI: approval card
>
> — `sad.md §6, US-04, verbatim` · full text: [sad.md](../sad.md)

> - Probes against paid services spend real money: tests use fakes, and the manual acceptance run sends single turns.
>
> — `sad.md §2, paid probes, verbatim` · full text: [sad.md](../sad.md)

> SCR-06: default, loading, empty, error, waiting
>
> — `screens.md §Screens, SCR-06, abridged` · full text: [screens.md](../screens.md)

**Task boundary:** Show exact edit or command requests, leave them unanswered until the person acts, and show a Cloud waiting state without auto-approval.

**Fallback:** when an inline is insufficient or disagrees with code, read the named source fully and follow it.

## Data delta

No DB changes.

## API contract

Internal — no new API surface.

## Acceptance criteria

### AC-12

> **Given** a thread on Devin in Devin's Ask mode
> **When** Devin wants to edit a file or run a command
> **Then** the person sees what Devin wants to do and decides, a refused action is not done and Devin is told so, and nothing is approved for the person when they do not answer: the turn stays open while the request waits, Stop refuses it and ends the turn, and after a restart of Dodaios the request is gone, the turn shows as interrupted and nothing was approved
>
> — `spec.md §5, AC-12, verbatim` · full text: [spec.md](../spec.md)
### AC-12c

> **Given** a cloud session that passes an approval request to the thread while the person is away
> **When** nobody answers
> **Then** the cloud session waits without the approval, the thread shows that Devin Cloud is waiting for the person's approval, and answering later lets it continue
>
> — `spec.md §5, AC-12c, verbatim` · full text: [spec.md](../spec.md)

## Checklist

- [ ] Make the scoped change in `dodaios/ui/web/frontend/src/components/agentchat/actionCard/ApprovalActionCard.tsx`, `dodaios/ui/web/frontend/src/components/agentic/threads/ThreadTimeline.tsx`.
- [ ] Add fake-driven tests for AC-12, AC-12c and inspect its negative branches.

## Edge cases

| Case | Observable result |
|---|---|
| Missing or stale prerequisite | No unapproved process, edit, cloud send or account charge starts; keep the thread draft. |
| Restart or retry | State comes from persisted records; do not infer a cloud session ended. |

## Definition of Done

- [ ] The tests for AC-12, AC-12c pass and the relevant screen states or API responses match their manifest.
- [ ] Selected tests and repository gates pass with no new startup work, secret leak or locale gap.
