---
status: Accepted
owner: "GVRO"
reviewers: ["Tech Lead"]
updated_at: "2026-12-13"
feature_size: "M"
ticket: "owner request 2026-12-12"
---

# 0003 — Preview with a fresh usage read and re-validate on answer

- **Status:** Accepted
- **Date:** 2026-12-13
- **Deciders:** GVRO

## Context

The card may have been created hours before the person taps. Allowance shown then can be wrong, and a
chosen account may have run out or the model list may fail (AC-03b, AC-12, AC-13).

## Decision drivers

- Spec AC-13: numbers are checked again at the moment of choice.
- Spec §6: step 2 opens ≤ 3 s p95 including the fresh read and model list.
- Usage reads are cached 60 s; `refresh=True` bypasses the cache.

## Considered options

1. **Read-only preview route (fresh read plus model list), and the answer re-checks the same account.**
2. **Trust the cached rows** and only fail after the switch.
3. **Re-read on every render.**

## Decision outcome

**Chosen:** Option 1. The preview is read-only and fails soft (back to step 1 with a note); the answer re-checks so a stale tab cannot send a turn to a spent account.

## Consequences

**Positive**
- Wrong allowance never decides a switch.
- Preview failure cannot move or block the conversation.

**Negative**
- One extra network read on provider tap, within the 3 s budget.

**Neutral**
- The preview is also the place to log read failures.

## Links

- Spec: [spec](../spec.md)
- SAD: [sad](../sad.md) §6
