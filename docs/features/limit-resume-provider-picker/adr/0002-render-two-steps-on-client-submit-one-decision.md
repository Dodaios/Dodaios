---
status: Accepted
owner: "GVRO"
reviewers: ["Tech Lead"]
updated_at: "2026-12-13"
feature_size: "M"
ticket: "owner request 2026-12-12"
---

# 0002 — Render the two steps on the client and submit one final decision

- **Status:** Accepted
- **Date:** 2026-12-13
- **Deciders:** GVRO

## Context

Step 1 to step 2 is a navigation inside one card. Writing the record after each tap would let a half-done
choice change or lock the conversation, which the spec forbids (AC-05).

## Decision drivers

- Spec AC-05: a half-done choice never moves the conversation.
- Spec AC-11: first completed answer wins across devices.
- Spec AC-14: locale parity.

## Considered options

1. **Client renders both steps; one answer carries the final decision** (`wait`, `never`, `retry`, or a switch naming provider, account and model).
2. **Server-side step state** with an answer per step.
3. **Two separate cards**, one per step.

## Decision outcome

**Chosen:** Option 1. Nothing is stored until the decision is complete, so silence stays 'wait'; the existing first-answer-wins lock covers devices. The server sends structured numbers and the frontend formats them in its own locale catalogs.

## Consequences

**Positive**
- No partial state to expire or reconcile.
- Percentages and times format in the viewer's locale.

**Negative**
- The frontend owns more logic and must be tested for step transitions.

**Neutral**
- The answer body gains an optional `decision` field; `option_index` still works for old clients.

## Links

- Spec: [spec](../spec.md)
- SAD: [sad](../sad.md) §4
