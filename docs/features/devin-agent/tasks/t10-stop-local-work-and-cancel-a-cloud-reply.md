---
id: T10
title: "Stop local work and cancel a Cloud reply"
layer: "app"
deps: ["T05", "T08", "T09"]
blocks: ["T16"]
acs: ["AC-14", "AC-15", "AC-16"]
files_hint: ["dodaios/agent_chat/runner_cli/drive.py", "dodaios/ui/web/agent_chat_routes/turns.py"]
owner: "Tech Lead"
estimate: "M"
context_budget: "M"
status: "done"
step: "COMMIT"
---

# T10 — Stop local work and cancel a Cloud reply

## Place in the sequence

- **Blocked by:** T05, T08, T09; **blocks:** T16. Tasks with overlapping file hints run in one serialized lane.

## Why (user story)

> **As a** person
> **I want** Stop to end local work and cancel a cloud reply with a clear session warning
> **So that** I can prevent further local edits and know when I must end a cloud session on Devin's site to stop credit use
>
> — `spec.md §4, US-05, verbatim` · full text: [spec.md](../spec.md)

This task delivers the stop local work and cancel a cloud reply slice of that story.

## Inlined context

> Svc->>Ext: cancels the current reply
>
> — `sad.md §6, US-05, verbatim` · full text: [sad.md](../sad.md)

> - Probes against paid services spend real money: tests use fakes, and the manual acceptance run sends single turns.
>
> — `sad.md §2, paid probes, verbatim` · full text: [sad.md](../sad.md)

**Task boundary:** End the local process tree; on Cloud cancel the reply, keep the same-session link and warning, and mark an end only on Devin confirmation.

**Fallback:** when an inline is insufficient or disagrees with code, read the named source fully and follow it.

## Data delta

No DB changes.

## API contract

Internal — no new API surface.

## Acceptance criteria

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

## Checklist

- [x] Make the scoped change in `dodaios/agent_chat/runner_cli/drive.py`, `dodaios/ui/web/agent_chat_routes/turns.py`.
- [x] Add fake-driven tests for AC-14, AC-15, AC-16 and inspect its negative branches.

## Edge cases

| Case | Observable result |
|---|---|
| Missing or stale prerequisite | No unapproved process, edit, cloud send or account charge starts; keep the thread draft. |
| Restart or retry | State comes from persisted records; do not infer a cloud session ended. |

## Definition of Done

- [x] The tests for AC-14, AC-15, AC-16 pass and the relevant screen states or API responses match their manifest.
- [x] Selected tests and repository gates pass with no new startup work, secret leak or locale gap.

## Verification limits

Proven against the ACP fake only. The one end Dodaios records is Devin refusing
to reload the session as gone (not found, ended, terminated, archived); a
network, sign-in or empty answer is never read as an end. T18 must confirm what
the real relay says, and whether it reports an end in any other way.
