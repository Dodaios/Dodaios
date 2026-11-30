---
id: T17
title: "Verify platform, locale and paid-call safety"
layer: "tests"
deps: ["T13", "T14", "T15", "T16", "T19"]
blocks: ["T18"]
acs: ["AC-04", "AC-19", "AC-20"]
files_hint: ["tests/unit/agent_chat", "tests/unit/workspace", "dodaios/ui/web/frontend/src/i18n/locales"]
owner: "Tech Lead"
estimate: "M"
context_budget: "M"
status: "in_progress"
step: "Dev preview verified; owner-account acceptance tracked in T18; shell-bash32 unavailable on Windows"
---

# T17 — Verify platform, locale and paid-call safety

## Place in the sequence

- **Blocked by:** T13, T14, T15, T16, T19; **blocks:** T18. Tasks with overlapping file hints run in one serialized lane.

## Why (user story)

> **As a** remote viewer
> **I want** to connect and use Devin on a Dodaios server that has no screen
> **So that** Devin works wherever Dodaios runs
>
> — `spec.md §4, US-07, verbatim` · full text: [spec.md](../spec.md)

This task delivers the verify platform, locale and paid-call safety slice of that story.

## Inlined context

> - Probes against paid services spend real money: tests use fakes, and the manual acceptance run sends single turns.
>
> — `sad.md §2, paid probes, verbatim` · full text: [sad.md](../sad.md)

> - Probes against paid services spend real money: tests use fakes, and the manual acceptance run sends single turns.
>
> — `sad.md §2, paid probes, verbatim` · full text: [sad.md](../sad.md)

**Task boundary:** Run fake-driven Windows, macOS and Linux paths, headless sign-in, locale parity, and the timed no-warmup check without a paid-provider loop.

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
### AC-19

> **Given** a Dodaios server with no screen, used by a remote viewer
> **When** the remote viewer connects Devin
> **Then** nothing tries to open a browser on the server, the remote viewer is guided to sign in on their own device and paste the token Devin gives them, the token is never shown back, kept in the conversation, written to Dodaios' settings or logs or placed where other programs on the server can read it, and the sign-in still holds after the server restarts
>
> — `spec.md §5, AC-19, verbatim` · full text: [spec.md](../spec.md)
### AC-20

> **Given** a Dodaios install that has never had the Devin CLI
> **When** Dodaios starts and is used
> **Then** it starts and works as before, and Devin appears only as entries that can be installed
>
> — `spec.md §5, AC-20, verbatim` · full text: [spec.md](../spec.md)

## Checklist

- [x] Make the scoped change in `tests/unit/agent_chat`, `tests/unit/workspace`, `dodaios/ui/web/frontend/src/i18n/locales`.
- [x] Add fake-driven tests for AC-04, AC-19, AC-20 and inspect its negative branches.

## Edge cases

| Case | Observable result |
|---|---|
| Missing or stale prerequisite | No unapproved process, edit, cloud send or account charge starts; keep the thread draft. |
| Restart or retry | State comes from persisted records; do not infer a cloud session ended. |

## Definition of Done

- [x] Fake-driven tests for AC-04, AC-19, AC-20 pass.
- [ ] Verify the screen states in the running Dev app and complete bounded owner-account acceptance.
- [ ] Complete every repository gate on a supported host; `shell-bash32` is unavailable on Windows.
