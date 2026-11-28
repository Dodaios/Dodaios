---
status: Accepted
owner: "GVRO"
reviewers: ["Tech Lead", "Security Lead"]
updated_at: "2026-11-28"
feature_size: "L"
ticket: "none"
---

# 0007 — End a cloud session on Stop with cancel, then forced close

- **Status:** Accepted
- **Date:** 2026-11-28
- **Deciders:** GVRO (owner) with the agent, during the design walk on 2026-11-28

## Context

ACP `session/cancel` ends the running prompt; it does not say the cloud session ended. The Devin CLI advertises `session/close` with a force flag. The spec claims an ended session only on Devin's confirmation and otherwise warns with the link.

## Decision drivers

- Spec AC-15, AC-16 and the NFR: a confirmed end, or a warning, within 15 s.
- Owner decision: Stop ends the cloud session.

## Considered options

1. **Cancel, then forced close, and claim the end only on a successful close answer**; without one within the budget, warn and keep the next message on the same session.
2. **Forced close without a cancel first** — one request instead of two and a faster end, but Devin gets no chance to wind down a write it is in the middle of.

## Decision outcome

**Chosen:** Cancel, then forced close. It is the only option that can confirm an end, and the warning covers a relay that does not support close.

## Consequences

**Positive**
- Only Devin Cloud is closed. A local Stop stays cancel plus the container kill (ADR-0002), so the next local message continues the same conversation (spec AC-14).

**Negative**
- Close is permanent: the next message opens a new cloud session, which the spec accepts (owner decision).

**Neutral**
- If a later CLI drops close for cloud sessions, the warning path applies automatically.

## Links

- Spec: [spec.md](../spec.md)
- SAD: [sad.md](../sad.md) §4, §6
