---
status: Accepted
owner: "GVRO"
reviewers: ["Tech Lead"]
updated_at: "2026-12-13"
feature_size: "M"
ticket: "owner request 2026-12-12"
---

# 0003 — Absorb failed turns while a retry is active and carry the person's message

- **Status:** Accepted
- **Date:** 2026-12-13
- **Deciders:** GVRO

## Context

Each refused try ends a turn exactly like the first failure, which today creates a card and a notice.
The person's own message also ends in a failed turn when Devin refuses it.

## Decision drivers

- Spec §6: 0 new error events per failed try.
- Spec AC-04: the person's message is sent at once and rides the retry.
- Spec AC-12: no card or notice from a refused try.

## Considered options

1. **Guard in the limit hook: an active retry absorbs the failed turn and stores its prompt as the carried message.**
2. **Suppress errors in the UI only.**
3. **Stop the retry when the person writes.**

## Decision outcome

**Chosen:** Option 1. The hook already sees every failed turn, so absorbing there keeps the timeline quiet and gives the retry the text to resend. The owner chose that the retry continues (2026-12-13).

## Consequences

**Positive**
- Timeline stays clean over thousands of tries.
- A person's message is never lost.

**Negative**
- The hook must distinguish its own retry tries from the person's sends.

**Neutral**
- Carried messages are kept in order; the latest try sends all pending ones as one turn.

## Links

- Spec: [spec](../spec.md)
- SAD: [sad](../sad.md) §4
