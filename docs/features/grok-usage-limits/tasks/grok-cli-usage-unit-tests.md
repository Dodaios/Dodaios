---
id: T2
title: "Add unit tests for Grok Build 2 CLI usage reader"
layer: "tests"
deps: ["T1"]
blocks: []
acs: ["AC-01", "AC-02", "AC-03", "AC-04", "AC-05", "AC-06", "AC-07"]
files_hint: ["tests/unit/test_agent_usage.py"]
owner: "GVRO"
estimate: "S"
context_budget: "S"
status: "done"
step: ""
---

# T2 — Add unit tests for Grok Build 2 CLI usage reader

## Place in the sequence

- **Blocked by:** T1 · **Blocks:** nothing.
- **Lane:** own lane.

## Why (user story)

> **As a** person with a Grok seat
> **I want** a clear message when Grok's usage could not be read
> **So that** I do not take a missing reading for an unused plan
>
> — `spec.md §4, US-02, verbatim` · full text: [spec.md](../spec.md)

## Inlined context

> Unit tests fake `resolve_grok_binary` and `subprocess.run` (no real `grok` run in CI) and isolate the existing 1.x tests from host CLI major version.
>
> — `spec.md §Test plan, abridged`

## Checklist

- [x] Pin `installed_grok_major` to `1` in the two existing 1.x Grok usage tests.
- [x] Update `test_grok_2_login_is_never_sent_to_the_xai_proxy` to cover AC-01 and AC-06.
- [x] Add tests covering clamping/severity, period mapping, `GROK_HOME` seat isolation, error cases (AC-04), missing binary (AC-05), signed-out/API-key seat (AC-07), and subprocess/worker-thread NFRs.

## Definition of Done

- [x] `tests/unit/test_agent_usage.py` and `tests/unit/test_grok_build_auth.py` pass with 0 failures.
- [x] lint clean.
