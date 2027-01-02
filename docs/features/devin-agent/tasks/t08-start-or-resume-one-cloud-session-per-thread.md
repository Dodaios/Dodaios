---
id: T08
title: "Start or resume one Cloud session per thread"
layer: "app"
deps: ["T05", "T07"]
blocks: ["T09", "T10", "T11", "T12"]
acs: ["AC-08", "AC-10", "AC-11"]
files_hint: ["dodaios/agent_chat/runner_cli/devin.py", "dodaios/agent_chat/runner_cli/plans.py"]
owner: "Tech Lead"
estimate: "M"
context_budget: "M"
status: "done"
step: "COMMIT"
---

# T08 — Start or resume one Cloud session per thread

## Place in the sequence

- **Blocked by:** T05, T07; **blocks:** T09, T10, T11, T12. Tasks with overlapping file hints run in one serialized lane.

## Why (user story)

> **As a** person
> **I want** to send a task to Devin Cloud from a thread and follow its cloud session there
> **So that** long work runs on Cognition's machine and comes back as a pull request
>
> — `spec.md §4, US-03, verbatim` · full text: [spec.md](../spec.md)

This task delivers the start or resume one cloud session per thread slice of that story.

## Inlined context

> Svc->>Ext: starts the cloud relay, opens a session, sends the task
>
> — `sad.md §6, US-03, verbatim` · full text: [sad.md](../sad.md)

> - Probes against paid services spend real money: tests use fakes, and the manual acceptance run sends single turns.
>
> — `sad.md §2, paid probes, verbatim` · full text: [sad.md](../sad.md)

**Task boundary:** Plan devin acp --cloud only after the person's message and gates, reuse a possibly live session, and show account-limit refusals without retry.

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
### AC-10

> **Given** a person whose Devin account cannot start a cloud session (no cloud access, no credit left, a payment problem or a usage limit)
> **When** the person sends a task to Devin Cloud
> **Then** the turn ends with Devin's reason in plain language, shown as an account limit rather than a failure, and nothing is retried on its own
>
> — `spec.md §5, AC-10, verbatim` · full text: [spec.md](../spec.md)
### AC-11

> **Given** a cloud session that waits for the person
> **When** the person answers in the thread
> **Then** the answer goes to the same cloud session, also when it was asleep, and no new cloud session starts
>
> — `spec.md §5, AC-11, verbatim` · full text: [spec.md](../spec.md)

## Checklist

- [x] Make the scoped change in `dodaios/agent_chat/runner_cli/devin.py`, `dodaios/agent_chat/runner_cli/plans.py`.
- [x] Add fake-driven tests for AC-08, AC-10, AC-11 and inspect its negative branches.

## Edge cases

| Case | Observable result |
|---|---|
| Missing or stale prerequisite | No unapproved process, edit, cloud send or account charge starts; keep the thread draft. |
| Restart or retry | State comes from persisted records; do not infer a cloud session ended. |

## Definition of Done

- [x] The tests for AC-08, AC-10, AC-11 pass and the relevant screen states or API responses match their manifest.
- [x] Selected tests and repository gates pass with no new startup work, secret leak or locale gap.

## Verification limits

Proven against the ACP fake only. T18 must confirm on the real relay:

- where it names the session page (only protocol metadata is read, never message text);
- the wording of its account refusals, which are recognised by keywords;
- how it takes the repository named in the opening context.
