---
id: T13
title: "Show install and account connection in the UI"
layer: "ui"
deps: ["T01", "T02"]
blocks: ["T17"]
acs: ["AC-01", "AC-02", "AC-03", "AC-19", "AC-19b", "AC-20"]
files_hint: ["dodaios/ui/web/frontend/src/components/agentic/AgentPicker.tsx", "dodaios/ui/web/frontend/src/views/apikeys/SubscriptionAccounts.tsx"]
owner: "Tech Lead"
estimate: "M"
context_budget: "M"
status: "in_progress"
step: "UI and fake-driven tests implemented; desktop Dev preview pending"
---

# T13 — Show install and account connection in the UI

## Place in the sequence

- **Blocked by:** T01, T02; **blocks:** T17. Tasks with overlapping file hints run in one serialized lane.

## Why (user story)

> **As a** person
> **I want** Dodaios to find or install Devin and sign me in
> **So that** both Devin entries are ready without a terminal
>
> — `spec.md §4, US-01, verbatim` · full text: [spec.md](../spec.md)

This task delivers the show install and account connection in the ui slice of that story.

## Inlined context

> Svc-->>UI: both entries not installed, install offered
>
> — `sad.md §6, US-01, verbatim` · full text: [sad.md](../sad.md)

> - Probes against paid services spend real money: tests use fakes, and the manual acceptance run sends single turns.
>
> — `sad.md §2, paid probes, verbatim` · full text: [sad.md](../sad.md)

> SCR-01: default, loading, empty, error, validation; SCR-02: default, loading, empty, error, validation; SCR-03: default, success, error, N/A: loading/empty/validation; SCR-04: default, loading, empty, error, success; SCR-09: default, loading, error, success, N/A: empty
>
> — `screens.md §Screens, SCR-01/SCR-02/SCR-03/SCR-04/SCR-09, abridged` · full text: [screens.md](../screens.md)

**Task boundary:** Wire both picker rows, background install progress, shared account name, browser sign-in and masked headless token input.

**Fallback:** when an inline is insufficient or disagrees with code, read the named source fully and follow it.

## Data delta

No DB changes.

## API contract

Internal — no new API surface.

## Acceptance criteria

### AC-01

> **Given** a person whose computer has the Devin CLI and who is not signed in to Devin
> **When** the person chooses to connect Devin and completes Devin's browser sign-in
> **Then** Devin and Devin Cloud both show as connected with the account's name, without a restart of Dodaios
>
> — `spec.md §5, AC-01, verbatim` · full text: [spec.md](../spec.md)
### AC-02

> **Given** a computer without the Devin CLI
> **When** the person opens the agent picker
> **Then** Devin and Devin Cloud show as not installed, the person is offered Cognition's installer for their operating system, which runs in the background with its progress shown and ends in a clear success or a reason it failed, and no turn can start on them until one is found
>
> — `spec.md §5, AC-02, verbatim` · full text: [spec.md](../spec.md)
### AC-03

> **Given** a thread on Devin or Devin Cloud whose Devin sign-in is missing or has expired
> **When** the person sends a message
> **Then** no work starts, the person is told that Devin needs signing in and is offered the sign-in, and the message stays in the composer to send again
>
> — `spec.md §5, AC-03, verbatim` · full text: [spec.md](../spec.md)
### AC-19

> **Given** a Dodaios server with no screen, used by a remote viewer
> **When** the remote viewer connects Devin
> **Then** nothing tries to open a browser on the server, the remote viewer is guided to sign in on their own device and paste the token Devin gives them, the token is never shown back, kept in the conversation, written to Dodaios' settings or logs or placed where other programs on the server can read it, and the sign-in still holds after the server restarts
>
> — `spec.md §5, AC-19, verbatim` · full text: [spec.md](../spec.md)
### AC-19b

> **Given** a Dodaios used by a person and by remote viewers, where Devin is signed in with one Devin account
> **When** a person or remote viewer signs Devin in, signs it out or changes its account
> **Then** only those Dodaios already lets change its settings can do it, they are told first that every Devin thread on this Dodaios will use that account and its credit, and each Devin entry names the account in use
>
> — `spec.md §5, AC-19b, verbatim` · full text: [spec.md](../spec.md)
### AC-20

> **Given** a Dodaios install that has never had the Devin CLI
> **When** Dodaios starts and is used
> **Then** it starts and works as before, and Devin appears only as entries that can be installed
>
> — `spec.md §5, AC-20, verbatim` · full text: [spec.md](../spec.md)

## Checklist

- [ ] Make the scoped change in `dodaios/ui/web/frontend/src/components/agentic/AgentPicker.tsx`, `dodaios/ui/web/frontend/src/views/apikeys/SubscriptionAccounts.tsx`.
- [ ] Add fake-driven tests for AC-01, AC-02, AC-03, AC-19, AC-19b, AC-20 and inspect its negative branches.

## Edge cases

| Case | Observable result |
|---|---|
| Missing or stale prerequisite | No unapproved process, edit, cloud send or account charge starts; keep the thread draft. |
| Restart or retry | State comes from persisted records; do not infer a cloud session ended. |

## Definition of Done

- [ ] The tests for AC-01, AC-02, AC-03, AC-19, AC-19b, AC-20 pass and the relevant screen states or API responses match their manifest.
- [ ] Selected tests and repository gates pass with no new startup work, secret leak or locale gap.
