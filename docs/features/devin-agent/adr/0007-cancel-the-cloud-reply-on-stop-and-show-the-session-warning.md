---
status: Accepted
owner: "GVRO"
reviewers: ["Tech Lead", "Security Lead"]
updated_at: "2026-11-28"
feature_size: "L"
ticket: "none"
---

# 0007 — Cancel the cloud reply on Stop and show the session warning

- **Status:** Accepted
- **Date:** 2026-11-28
- **Deciders:** GVRO (owner) with the agent, during the design walk on 2026-11-28

## Context

ACP `session/cancel` ends the running prompt; it does not say the cloud session ended. The local Devin connection advertises forced close, but the cloud connection advertises no close or delete operation. The owner chose to keep Devin Cloud with this limitation shown explicitly.

## Decision drivers

- Spec AC-15, AC-16 and the NFR: cancel the reply and show the warning and link within 15 s; claim a session end only when confirmed.
- Owner decision: keep Devin Cloud available despite the current lack of a session-close operation.

## Considered options

1. **Cancel the current reply, warn that the session may keep working and using credit, and link to its page**; reuse the same session until Devin confirms it ended.
2. **Delay the Devin Cloud entry until a session-close operation is available** — preserves the original Stop expectation but postpones cloud use.

## Decision outcome

**Chosen:** Cancel and warn, while keeping Devin Cloud available. Never send a close request the cloud connection does not advertise or claim that killing its local relay ends remote work.

## Consequences

**Positive**
- The person sees the credit risk and the session link immediately. A local Stop stays cancel plus the container kill (ADR-0002), so the next local message continues the same conversation (spec AC-14).

**Negative**
- The person may need to end the cloud session on Devin's site. Until its end is confirmed, the next message goes to that same session and Dodaios starts no duplicate.

**Neutral**
- A later CLI may add a cloud close operation; it requires a new verified design decision before Stop promises a confirmed end.

## Probe result (2026-11-28)

The cloud connection advertises only session listing: no close and no delete. Today Stop on Devin Cloud is a cancel followed by the warning with the link to end the session in Devin. The local agent's forced close is not used for the cloud session.

## Links

- Spec: [spec.md](../spec.md)
- SAD: [sad.md](../sad.md) §4, §6
