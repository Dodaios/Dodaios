---
status: Accepted
owner: "GVRO"
reviewers: ["Tech Lead", "Security Lead"]
updated_at: "2026-11-28"
feature_size: "L"
ticket: "none"
---

# 0001 — Drive both Devin entries over ACP through the Devin CLI

- **Status:** Accepted
- **Date:** 2026-11-28
- **Deciders:** GVRO (owner) with the agent, during the design walk on 2026-11-28

## Context

Dodaios must show Devin's work in a thread (text, steps, tool calls, approval requests), continue a conversation, and stop it. The Devin CLI offers a plain-text print mode, an ACP server (`devin acp`, with `--cloud` for a relay to Devin's cloud) and, outside the CLI, a REST API that needs an API key. The owner chose the Devin sign-in over an API key.

## Decision drivers

- Spec AC-05, AC-08: steps and messages appear as Devin works.
- Spec AC-12: Devin's approval requests reach the person.
- Spec AC-14, AC-15: Stop is a real stop.
- Constraint: the owner chose the Devin sign-in, so the REST API (key-based) is out.

## Considered options

1. **ACP through the Devin CLI** (`devin acp`, `devin acp --cloud`) — structured updates, permission requests, `session/load` and `session/cancel`; only the local connection advertises `session/close`, and the existing transport-free client speaks the shared operations.
2. **Print mode** (`devin -p`) — one process per turn with plain text only: no steps, no tool calls, no approval relay, no documented way to read the session id.

## Decision outcome

**Chosen:** ACP through the Devin CLI. It is the only option that meets AC-05, AC-08 and AC-12 with the sign-in the owner chose, and it reuses `dodaios/agent_runtimes/acp.py`.

## Consequences

**Positive**
- One client for both entries; the local agent and the cloud relay differ only in one flag.
- Capabilities are read from `initialize`, so a CLI update keeps working while the protocol does.

**Negative**
- Devin's own extensions (modes, model, local close, handoff) sit in `_meta` and capability flags that Cognition may change; each needs a fallback (§11). The cloud connection currently has no close operation.

**Neutral**
- A key-based REST connection can be added later as its own feature without changing this one.

## Links

- Spec: [spec.md](../spec.md)
- SAD: [sad.md](../sad.md) §4
