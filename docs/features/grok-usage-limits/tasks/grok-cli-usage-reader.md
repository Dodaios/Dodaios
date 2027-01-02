---
id: T1
title: "Read Grok Build 2 unified-login plan usage from grok usage --json"
layer: "app"
deps: []
blocks: ["T2"]
acs: ["AC-01", "AC-02", "AC-03", "AC-04", "AC-05", "AC-06", "AC-07"]
files_hint: ["dodaios/grok_build_auth.py", "dodaios/agent_usage.py"]
owner: "GVRO"
estimate: "S"
context_budget: "S"
status: "done"
step: ""
---

# T1 — Read Grok Build 2 unified-login plan usage from grok usage --json

## Place in the sequence

- **Blocked by:** nothing · **Blocks:** T2 — Add unit tests for Grok Build 2 CLI usage reader.
- **Lane:** own lane.

## Why (user story)

> **As a** person with a Grok seat
> **I want** the agents panel to show how much of Grok's plan limit I have used and when it resets
> **So that** I know before a turn fails on the limit
>
> — `spec.md §4, US-01, verbatim` · full text: [spec.md](../spec.md)

## Inlined context

> Replace the unified-login "unsupported" branch of `_grok_build_usage` with a call to `_grok_cli_usage(account)` running `grok usage --json` with the seat's `GROK_HOME`, 20 s timeout, `NO_WINDOW_CREATIONFLAGS`, and UTF-8 decoding. Never send the unified login token over HTTP.
>
> — `sad.md §4-§5, abridged`

## Data delta

No DB changes.

## API contract

No API changes.

## Checklist

- [x] Expose `resolve_grok_binary()` in `dodaios/grok_build_auth.py`.
- [x] Add `_grok_period_minutes`, `_parse_grok_cli_usage`, and `_grok_cli_usage` in `dodaios/agent_usage.py`.
- [x] Wire `_grok_build_usage`'s unified-login branch to `_grok_cli_usage(account)` while keeping the 1.x HTTP reader intact.

## Definition of Done

- [x] `dodaios/agent_usage.py` stays strictly under 2000 lines and passes `function-size`.
- [x] Every subprocess call passes `NO_WINDOW_CREATIONFLAGS`, `encoding="utf-8"`, and `timeout=20.0`.
- [x] lint + gates clean.
