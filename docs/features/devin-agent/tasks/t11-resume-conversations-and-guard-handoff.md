---
id: T11
title: "Resume conversations and guard handoff"
layer: "app"
deps: ["T08", "T06"]
blocks: ["T16"]
acs: ["AC-17", "AC-18", "AC-18b"]
files_hint: ["dodaios/agent_chat/thread_handoff.py", "dodaios/agent_chat/runner_cli/turn.py"]
owner: "Tech Lead"
estimate: "M"
context_budget: "M"
status: "done"
step: "COMMIT"
---

# T11 — Resume conversations and guard handoff

## Place in the sequence

- **Blocked by:** T08, T06; **blocks:** T16. Tasks with overlapping file hints run in one serialized lane.

## Why (user story)

> **As a** person
> **I want** my next message, also after a restart or a switch of coding agent, to continue the same conversation
> **So that** I never repeat the context
>
> — `spec.md §4, US-06, verbatim` · full text: [spec.md](../spec.md)

This task delivers the resume conversations and guard handoff slice of that story.

## Inlined context

> Svc->>Ext: new conversation with the history so far
>
> — `sad.md §6, US-06, verbatim` · full text: [sad.md](../sad.md)

> - Probes against paid services spend real money: tests use fakes, and the manual acceptance run sends single turns.
>
> — `sad.md §2, paid probes, verbatim` · full text: [sad.md](../sad.md)

**Task boundary:** Keep native ids per provider, replay allowed transcript on a lost session, and use pickup only after transfer semantics are verified for that direction.

**Fallback:** when an inline is insufficient or disagrees with code, read the named source fully and follow it.

## Data delta

No DB changes.

## API contract

Internal — no new API surface.

## Acceptance criteria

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
### AC-18b

> **Given** a thread whose last turn ran on Devin in a project folder with uncommitted changes, or on Devin Cloud
> **When** the person switches it between Devin and Devin Cloud
> **Then** Devin's own handoff is used only where its transfer behaviour has been verified for that direction and this session supports it; before any uncommitted changes or conversation go to Cognition's service the person sees what will be sent and confirms or cancels, and cancelling moves nothing; when handoff is unavailable or unverified, the person is told that only the conversation so far is sent, and uncommitted changes are not claimed to move automatically or pushed by Dodaios
>
> — `spec.md §5, AC-18b, verbatim` · full text: [spec.md](../spec.md)

## Checklist

- [x] Make the scoped change in `dodaios/agent_chat/thread_handoff.py`, `dodaios/agent_chat/runner_cli/turn.py`.
- [x] Add fake-driven tests for AC-17, AC-18, AC-18b and inspect its negative branches.

## Edge cases

| Case | Observable result |
|---|---|
| Missing or stale prerequisite | No unapproved process, edit, cloud send or account charge starts; keep the thread draft. |
| Restart or retry | State comes from persisted records; do not infer a cloud session ended. |

## Definition of Done

- [x] The tests for AC-17, AC-18, AC-18b pass and the relevant screen states or API responses match their manifest.
- [x] Selected tests and repository gates pass with no new startup work, secret leak or locale gap.

## Notes

- No handoff direction is verified, so the transcript is the only path and a
  typed `/handoff` is refused on the local entry.
- The visible confirmation of AC-18b is the Cloud send dialog (T15).
