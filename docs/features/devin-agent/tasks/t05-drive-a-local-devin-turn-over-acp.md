---
id: T05
title: "Drive a local Devin turn over ACP"
layer: "app"
deps: ["T01", "T04"]
blocks: ["T06", "T08", "T10"]
acs: ["AC-04", "AC-05", "AC-07"]
files_hint: ["dodaios/agent_chat/runner_cli/devin.py", "dodaios/agent_chat/runner_cli/plans.py", "tests/fakes"]
owner: "Tech Lead"
estimate: "M"
context_budget: "M"
status: "todo"
step: ""
---

# T05 — Drive a local Devin turn over ACP

## Place in the sequence

- **Blocked by:** T01, T04; **blocks:** T06, T08, T10. Tasks with overlapping file hints run in one serialized lane.

## Why (user story)

> **As a** person
> **I want** to send Devin a task in a thread and watch it work in my project folder
> **So that** its edits land in my files like the other coding agents' edits
>
> — `spec.md §4, US-02, verbatim` · full text: [spec.md](../spec.md)

This task delivers the drive a local devin turn over acp slice of that story.

## Inlined context

> Svc->>Ext: starts the local agent in the turn container, opens or loads the session, sets mode and model
>
> — `sad.md §6, US-02, verbatim` · full text: [sad.md](../sad.md)

> - Probes against paid services spend real money: tests use fakes, and the manual acceptance run sends single turns.
>
> — `sad.md §2, paid probes, verbatim` · full text: [sad.md](../sad.md)

**Task boundary:** Plan devin acp in the thread CLI runner, preserve containment and structured events, and prove readiness checks never create a session or prompt.

**Fallback:** when an inline is insufficient or disagrees with code, read the named source fully and follow it.

## Data delta

No DB changes.

## API contract

Internal — no new API surface.

## Acceptance criteria

### AC-04

> **Given** the rule that only a message from the person starts Devin's work
> **When** Dodaios checks whether Devin is installed and signed in, starts, restarts, opens or reopens a thread, or prepares an agent ahead of the first message as it does for other coding agents
> **Then** no Devin conversation and no cloud session is started, loaded, resumed or woken, no test or warm-up prompt is sent to Devin or Devin Cloud, and no credit is used; the only things Dodaios may ask Devin then are whether it is installed and signed in, the account's name, its models, and the status of a cloud session it already knows
>
> — `spec.md §5, AC-04, verbatim` · full text: [spec.md](../spec.md)
### AC-05

> **Given** a person in a thread on Devin in a project folder, with permission to accept edits
> **When** the person sends a task
> **Then** Devin's answer and each step (files read and edited, commands run, its plan) appear in the thread while it works, the edits are in the project folder, and the turn ends when Devin finishes
>
> — `spec.md §5, AC-05, verbatim` · full text: [spec.md](../spec.md)
### AC-07

> **Given** a turn on Devin in progress
> **When** Devin's program ends unexpectedly or cannot open the project folder
> **Then** the turn ends with the reason in plain language, the work shown so far stays in the thread, and the next message can continue
>
> — `spec.md §5, AC-07, verbatim` · full text: [spec.md](../spec.md)

## Checklist

- [ ] Make the scoped change in `dodaios/agent_chat/runner_cli/devin.py`, `dodaios/agent_chat/runner_cli/plans.py`, `tests/fakes`.
- [ ] Add fake-driven tests for AC-04, AC-05, AC-07 and inspect its negative branches.

## Edge cases

| Case | Observable result |
|---|---|
| Missing or stale prerequisite | No unapproved process, edit, cloud send or account charge starts; keep the thread draft. |
| Restart or retry | State comes from persisted records; do not infer a cloud session ended. |

## Definition of Done

- [ ] The tests for AC-04, AC-05, AC-07 pass and the relevant screen states or API responses match their manifest.
- [ ] Selected tests and repository gates pass with no new startup work, secret leak or locale gap.
