---
id: T02
title: "Connect the shared Devin account"
layer: "app"
deps: ["T01"]
blocks: ["T13"]
acs: ["AC-01", "AC-03", "AC-19", "AC-19b"]
files_hint: ["dodaios/agent_accounts.py", "dodaios/agent_login_flow.py", "dodaios/ui/web/agent_accounts_routes.py"]
owner: "Tech Lead"
estimate: "M"
context_budget: "M"
status: "in_progress"
step: "REVIEW"
---

# T02 — Connect the shared Devin account

## Place in the sequence

- **Blocked by:** T01; **blocks:** T13. Tasks with overlapping file hints run in one serialized lane.

## Why (user story)

> **As a** remote viewer
> **I want** to connect and use Devin on a Dodaios server that has no screen
> **So that** Devin works wherever Dodaios runs
>
> — `spec.md §4, US-07, verbatim` · full text: [spec.md](../spec.md)

This task delivers the connect the shared devin account slice of that story.

## Inlined context

> Svc->>Ext: hands the token to the sign-in on its input only
>
> — `sad.md §6, US-07, verbatim` · full text: [sad.md](../sad.md)

> - Probes against paid services spend real money: tests use fakes, and the manual acceptance run sends single turns.
>
> — `sad.md §2, paid probes, verbatim` · full text: [sad.md](../sad.md)

**Task boundary:** Use the existing login-flow service for browser sign-in and headless token input; enforce settings authority and never echo or persist the token in Dodaios.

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

## Checklist

- [ ] Make the scoped change in `dodaios/agent_accounts.py`, `dodaios/agent_login_flow.py`, `dodaios/ui/web/agent_accounts_routes.py`.
- [ ] Add fake-driven tests for AC-01, AC-03, AC-19, AC-19b and inspect its negative branches.

## Edge cases

| Case | Observable result |
|---|---|
| Missing or stale prerequisite | No unapproved process, edit, cloud send or account charge starts; keep the thread draft. |
| Restart or retry | State comes from persisted records; do not infer a cloud session ended. |

## Definition of Done

- [ ] The tests for AC-01, AC-03, AC-19, AC-19b pass and the relevant screen states or API responses match their manifest.
- [ ] Selected tests and repository gates pass with no new startup work, secret leak or locale gap.

## Still open

Reopened on review: the first commit does not meet AC-01, AC-03 or AC-19.

- The sign-in command is `devin setup`; ADR-0011 names `devin auth login`, with
  `--force-manual-token-flow` on a computer with no screen.
- The account declares no login markers, so Dodaios reads it as not signed in and
  the guided sign-in can never report success.
- Nothing checks the sign-in before a send, and no account name is read.

All three depend on what `devin auth status` prints, which has not been captured.
