---
id: T18
title: "Run bounded owner-account acceptance"
layer: "tests"
deps: ["T17"]
blocks: []
acs: ["AC-08", "AC-12b", "AC-18b"]
files_hint: ["docs/features/devin-agent/_audit", "tests/fakes"]
owner: "Tech Lead"
estimate: "M"
context_budget: "M"
status: "in_progress"
step: "Bounded turns recorded; Cloud answer unresolved and owner suspended further paid probes"
---

# T18 — Run bounded owner-account acceptance

## Place in the sequence

- **Blocked by:** T17; **blocks:** none. Tasks with overlapping file hints run in one serialized lane.

## Why (user story)

> **As a** person
> **I want** my next message, also after a restart or a switch of coding agent, to continue the same conversation
> **So that** I never repeat the context
>
> — `spec.md §4, US-06, verbatim` · full text: [spec.md](../spec.md)

This task delivers the run bounded owner-account acceptance slice of that story.

## Inlined context

> - Probes against paid services spend real money: tests use fakes, and the manual acceptance run sends single turns.
>
> — `sad.md §2, paid probes, verbatim` · full text: [sad.md](../sad.md)

> - Probes against paid services spend real money: tests use fakes, and the manual acceptance run sends single turns.
>
> — `sad.md §2, paid probes, verbatim` · full text: [sad.md](../sad.md)

**Task boundary:** With the owner's authenticated plan, run one local and one Cloud turn at most, record offered modes and approval/handoff behavior, and leave unverified handoff on transcript fallback.

**Fallback:** when an inline is insufficient or disagrees with code, read the named source fully and follow it.

## Data delta

No DB changes.

## API contract

Internal — no new API surface.

## Acceptance criteria

### AC-08

> **Given** a person in a thread on Devin Cloud in a project folder whose repository Devin can reach
> **When** the person sends a task
> **Then** a cloud session starts, the thread links to its page, Devin's messages appear as they arrive, a pull request Devin opens is shown as a link, and the turn ends when Devin finishes or waits for the person
>
> — `spec.md §5, AC-08, verbatim` · full text: [spec.md](../spec.md)
### AC-12b

> **Given** a thread on Devin, or on Devin Cloud where Devin accepts a mode for its cloud sessions
> **When** the person picks one of the modes Devin offers (today Ask, Plan, Code, Smart, Bypass)
> **Then** each mode is explained in one line where it is picked, the mode applies from the next action Devin takes (also during a turn), the thread keeps one mode for both Devin entries and keeps it after a restart, a mode Devin stops offering falls back to Ask with a notice, and a thread that comes to Devin from another coding agent starts in Ask; where Devin Cloud does not accept a mode, its entry says that its approvals follow the account's cloud settings instead
>
> — `spec.md §5, AC-12b, verbatim` · full text: [spec.md](../spec.md)
### AC-18b

> **Given** a thread whose last turn ran on Devin in a project folder with uncommitted changes, or on Devin Cloud
> **When** the person switches it between Devin and Devin Cloud
> **Then** Devin's own handoff is used only where its transfer behaviour has been verified for that direction and this session supports it; before any uncommitted changes or conversation go to Cognition's service the person sees what will be sent and confirms or cancels, and cancelling moves nothing; when handoff is unavailable or unverified, the person is told that only the conversation so far is sent, and uncommitted changes are not claimed to move automatically or pushed by Dodaios
>
> — `spec.md §5, AC-18b, verbatim` · full text: [spec.md](../spec.md)

## Checklist

- [ ] Make the scoped change in `docs/features/devin-agent/_audit`, `tests/fakes`.
- [ ] Add fake-driven tests for AC-08, AC-12b, AC-18b and inspect its negative branches.

## Edge cases

| Case | Observable result |
|---|---|
| Missing or stale prerequisite | No unapproved process, edit, cloud send or account charge starts; keep the thread draft. |
| Restart or retry | State comes from persisted records; do not infer a cloud session ended. |

## Definition of Done

- [ ] The tests for AC-08, AC-12b, AC-18b pass and the relevant screen states or API responses match their manifest.
- [ ] Selected tests and repository gates pass with no new startup work, secret leak or locale gap.

Preflight evidence and the bounded procedure: [t18-preflight-2026-11-30.md](../_audit/t18-preflight-2026-11-30.md).
