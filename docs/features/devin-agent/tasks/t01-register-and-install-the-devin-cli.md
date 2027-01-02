---
id: T01
title: "Register and install the Devin CLI"
layer: "wiring"
deps: []
blocks: ["T02", "T05", "T13"]
acs: ["AC-02", "AC-20"]
files_hint: ["dodaios/workspace/agents.py", "dodaios/workspace/devin_cli.py", "dodaios/agent_chat/catalog.py", "dodaios/ui/web/cli_routes.py"]
owner: "Tech Lead"
estimate: "M"
context_budget: "M"
status: "done"
step: "COMMIT"
---

# T01 — Register and install the Devin CLI

## Place in the sequence

- **Blocked by:** none; **blocks:** T02, T05, T13. Tasks with overlapping file hints run in one serialized lane.

## Why (user story)

> **As a** person
> **I want** Dodaios to find or install Devin and sign me in
> **So that** both Devin entries are ready without a terminal
>
> — `spec.md §4, US-01, verbatim` · full text: [spec.md](../spec.md)

This task delivers the register and install the devin cli slice of that story.

## Inlined context

> Svc->>Ext: runs Cognition's installer in the background
>
> — `sad.md §6, US-01, verbatim` · full text: [sad.md](../sad.md)

> - Probes against paid services spend real money: tests use fakes, and the manual acceptance run sends single turns.
>
> — `sad.md §2, paid probes, verbatim` · full text: [sad.md](../sad.md)

**Task boundary:** Resolve the CLI from PATH and official install locations, register one agent and two picker rows, and use the background install job without starting ACP.

**Fallback:** when an inline is insufficient or disagrees with code, read the named source fully and follow it.

## Data delta

No DB changes.

## API contract

Internal — no new API surface.

## Acceptance criteria

### AC-02

> **Given** a computer without the Devin CLI
> **When** the person opens the agent picker
> **Then** Devin and Devin Cloud show as not installed, the person is offered Cognition's installer for their operating system, which runs in the background with its progress shown and ends in a clear success or a reason it failed, and no turn can start on them until one is found
>
> — `spec.md §5, AC-02, verbatim` · full text: [spec.md](../spec.md)
### AC-20

> **Given** a Dodaios install that has never had the Devin CLI
> **When** Dodaios starts and is used
> **Then** it starts and works as before, and Devin appears only as entries that can be installed
>
> — `spec.md §5, AC-20, verbatim` · full text: [spec.md](../spec.md)

## Checklist

- [ ] Make the scoped change in `dodaios/workspace/agents.py`, `dodaios/workspace/devin_cli.py`, `dodaios/agent_chat/catalog.py`, `dodaios/ui/web/cli_routes.py`.
- [ ] Add fake-driven tests for AC-02, AC-20 and inspect its negative branches.

## Edge cases

| Case | Observable result |
|---|---|
| Missing or stale prerequisite | No unapproved process, edit, cloud send or account charge starts; keep the thread draft. |
| Restart or retry | State comes from persisted records; do not infer a cloud session ended. |

## Definition of Done

- [ ] The tests for AC-02, AC-20 pass and the relevant screen states or API responses match their manifest.
- [ ] Selected tests and repository gates pass with no new startup work, secret leak or locale gap.
