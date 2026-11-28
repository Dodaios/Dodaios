---
status: Accepted
owner: "GVRO"
reviewers: ["Tech Lead", "Security Lead"]
updated_at: "2026-11-28"
feature_size: "L"
ticket: "none"
---

# 0003 — Plan Devin turns in the thread CLI runner on one registry entry

- **Status:** Accepted
- **Date:** 2026-11-28
- **Deciders:** GVRO (owner) with the agent, during the design walk on 2026-11-28

## Context

Coding agents appear in threads through two registries: the Agentic IDE registry (`dodaios/workspace/agents.py`) and the chat catalog (`dodaios/agent_chat/catalog.py`), whose rows name a runner. The two ACP runtimes Dodaios drives today are Society runtimes (`dodaios/agent_runtimes`, `runner_acp.py`), whose planner refuses any session that is not a Society agent's. The owner decided that Devin is a thread agent only.

## Decision drivers

- Spec §3: no Society or delegate use.
- Spec AC-18: switching between coding agents works as for the others.
- Owner decision: two picker entries.

## Considered options

1. **A thread planner in `runner_cli/devin.py`**, one registry entry `devin`, two catalog rows (`devin` on runner `devin-cli`, `devin-cloud` on runner `devin-cloud-cli`) — plans hand an `AcpTurn` to the CLI runner through `CliPlan.acp`.
2. **Register Devin as a third agent runtime now, hidden from the Society switcher, and open `runner_acp` to threads** — prepares a later Society use and reuses the runtime driver shape; the owner rejected it in the design walk as work for a use not planned.

## Decision outcome

**Chosen:** The thread planner. It touches only the thread path, keeps the Society code unchanged, and uses the seam the CLI runner already has for ACP turns.

## Consequences

**Positive**
- Install, picker, model list and permission ladders come from the existing per-runner tables.
- The warm pool, which only knows Society runtimes, never sees Devin (ADR-0004).

**Negative**
- Some launch logic of the runtime drivers (binary lookup, readiness) is repeated in a small Devin helper module rather than shared.

**Neutral**
- Offering Devin to Society later means adding a runtime driver that reuses the same helper module.

## Links

- Spec: [spec.md](../spec.md)
- SAD: [sad.md](../sad.md) §4, §5
