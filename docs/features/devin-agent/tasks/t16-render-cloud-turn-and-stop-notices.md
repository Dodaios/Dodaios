---
id: T16
title: "Render Cloud turn and Stop notices"
layer: "ui"
deps: ["T09", "T10", "T11"]
blocks: ["T17"]
acs: ["AC-07", "AC-08", "AC-10", "AC-11b", "AC-14", "AC-15", "AC-16", "AC-16b", "AC-17", "AC-18"]
files_hint: ["dodaios/ui/web/frontend/src/components/agentic/threads/ThreadTimeline.tsx"]
owner: "Tech Lead"
estimate: "M"
context_budget: "M"
status: "in_progress"
step: "Cloud notices and links tested; desktop Dev preview pending"
---

# T16 — Render Cloud turn and Stop notices

## Place in the sequence

- **Blocked by:** T09, T10, T11; **blocks:** T17. Tasks with overlapping file hints run in one serialized lane.

## Why (user story)

> **As a** person
> **I want** Stop to end local work and cancel a cloud reply with a clear session warning
> **So that** I can prevent further local edits and know when I must end a cloud session on Devin's site to stop credit use
>
> — `spec.md §4, US-05, verbatim` · full text: [spec.md](../spec.md)

This task delivers the render cloud turn and stop notices slice of that story.

## Inlined context

> Svc-->>UI: thread events, links
>
> — `sad.md §6, US-03, verbatim` · full text: [sad.md](../sad.md)

> - Probes against paid services spend real money: tests use fakes, and the manual acceptance run sends single turns.
>
> — `sad.md §2, paid probes, verbatim` · full text: [sad.md](../sad.md)

> SCR-05: default, loading, empty, success, error, warning, validation; SCR-11: default, success, error, N/A: loading/empty/validation
>
> — `screens.md §Screens, SCR-05/SCR-11, abridged` · full text: [screens.md](../screens.md)

**Task boundary:** Show streamed work, account limits, quiet turns, Stop warning and confirmed ends without claiming remote termination.

**Fallback:** when an inline is insufficient or disagrees with code, read the named source fully and follow it.

## Data delta

No DB changes.

## API contract

Internal — no new API surface.

## Acceptance criteria

### AC-07

> **Given** a turn on Devin in progress
> **When** Devin's program ends unexpectedly or cannot open the project folder
> **Then** the turn ends with the reason in plain language, the work shown so far stays in the thread, and the next message can continue
>
> — `spec.md §5, AC-07, verbatim` · full text: [spec.md](../spec.md)
### AC-08

> **Given** a person in a thread on Devin Cloud in a project folder whose repository Devin can reach
> **When** the person sends a task
> **Then** a cloud session starts, the thread links to its page, Devin's messages appear as they arrive, a pull request Devin opens is shown as a link, and the turn ends when Devin finishes or waits for the person
>
> — `spec.md §5, AC-08, verbatim` · full text: [spec.md](../spec.md)
### AC-10

> **Given** a person whose Devin account cannot start a cloud session (no cloud access, no credit left, a payment problem or a usage limit)
> **When** the person sends a task to Devin Cloud
> **Then** the turn ends with Devin's reason in plain language, shown as an account limit rather than a failure, and nothing is retried on its own
>
> — `spec.md §5, AC-10, verbatim` · full text: [spec.md](../spec.md)
### AC-11b

> **Given** the rule that a thread has at most one cloud session working at a time
> **When** a cloud session stays quiet for a long time (setting up its machine, a long build, asleep) or the turn that started it ended without a clear finish
> **Then** the thread does not report a failure for a session that is still working; after 10 minutes with no news from Devin the turn ends as "Devin Cloud still working" with its link and the thread is free again; the next message goes to that same cloud session instead of starting a second one, and a cloud session counts as gone only when Devin reports it ended or failed
>
> — `spec.md §5, AC-11b, verbatim` · full text: [spec.md](../spec.md)
### AC-14

> **Given** a turn on Devin in progress
> **When** the person presses Stop
> **Then** Devin stops, makes no further edits or commands, also from any part of Devin that keeps running in the background, the commands it had already started (a server, a build) are ended too, the thread says the turn was stopped, and the next message continues the same Devin conversation
>
> — `spec.md §5, AC-14, verbatim` · full text: [spec.md](../spec.md)
### AC-15

> **Given** a turn on Devin Cloud in progress
> **When** the person presses Stop
> **Then** the current reply is cancelled, the thread warns within 15 seconds that the cloud session may keep working and using credit, keeps the link to its page so the person can end it there, and does not claim the session ended without confirmation; while the session may still exist, the next message goes to that same session rather than starting a second one
>
> — `spec.md §5, AC-15, verbatim` · full text: [spec.md](../spec.md)
### AC-16

> **Given** a turn on Devin Cloud after the person pressed Stop
> **When** Devin later confirms the cloud session ended, or the person ends it on Devin's site and Devin reports that end
> **Then** the thread records the confirmed end, keeps the link, and the next message may start a new cloud session with the conversation so far, subject to the choice in AC-11c; without that confirmation AC-15's warning and same-session rule remain in force
>
> — `spec.md §5, AC-16, verbatim` · full text: [spec.md](../spec.md)
### AC-16b

> **Given** a turn on Devin Cloud in progress
> **When** Dodaios closes, crashes or the computer sleeps before the turn ends
> **Then** when the thread is next opened it says the cloud session may still be working, with its link, what the session did meanwhile is filled into the thread as soon as Dodaios can read it without waking the session, or else with the next message, and the next message goes to that same cloud session instead of starting another
>
> — `spec.md §5, AC-16b, verbatim` · full text: [spec.md](../spec.md)
### AC-17

> **Given** a thread whose last turn ran on Devin or Devin Cloud
> **When** the person sends the next message, also after Dodaios restarted
> **Then** it continues the same Devin conversation, and when Devin no longer has it, a new one starts with the conversation so far (for Devin Cloud, as the thread's choice in AC-11c allows) and the person is told
>
> — `spec.md §5, AC-17, verbatim` · full text: [spec.md](../spec.md)
### AC-18

> **Given** a thread that has run on another coding agent
> **When** the person switches it to Devin or Devin Cloud between turns, or between those two
> **Then** the next turn receives the conversation so far (for Devin Cloud, after the choice in AC-11c), and Devin Cloud is told that edits made locally are only in its repository once pushed
>
> — `spec.md §5, AC-18, verbatim` · full text: [spec.md](../spec.md)

## Checklist

- [ ] Make the scoped change in `dodaios/ui/web/frontend/src/components/agentic/threads/ThreadTimeline.tsx`.
- [ ] Add fake-driven tests for AC-07, AC-08, AC-10, AC-11b, AC-14, AC-15, AC-16, AC-16b, AC-17, AC-18 and inspect its negative branches.

## Edge cases

| Case | Observable result |
|---|---|
| Missing or stale prerequisite | No unapproved process, edit, cloud send or account charge starts; keep the thread draft. |
| Restart or retry | State comes from persisted records; do not infer a cloud session ended. |

## Definition of Done

- [ ] The tests for AC-07, AC-08, AC-10, AC-11b, AC-14, AC-15, AC-16, AC-16b, AC-17, AC-18 pass and the relevant screen states or API responses match their manifest.
- [ ] Selected tests and repository gates pass with no new startup work, secret leak or locale gap.
