---
status: Accepted
owner: "GVRO"
reviewers: ["Tech Lead"]
updated_at: "2026-12-13"
feature_size: "M"
ticket: "owner request 2026-12-12"
---

# 0001 — Run the retry as a decision on the pending record

- **Status:** Accepted
- **Date:** 2026-12-13
- **Deciders:** GVRO

## Context

The app already has one waiting record per conversation and a scheduler that ticks every 30 s. The
retry must not create a second waiting mechanism that could also fire at a guessed reset time (AC-12).

## Decision drivers

- Spec AC-06 and AC-12: one try at a time, one waiting mechanism per conversation.
- Spec §6: interval 30 s ± 2 s.
- limit-auto-resume ADR-0002: the pending record is the single source of truth.

## Considered options

1. **`decision=retry` on the existing pending record, driven by the existing tick.**
2. **A separate retry task per conversation** with its own timer.
3. **Shorten the wait to 30 s** and reuse the wait path unchanged.

## Decision outcome

**Chosen:** Option 1. The unique waiting row is already the lock, restart re-arm already exists, and the reset-time wait cannot fire because the record's decision is `retry`.

## Consequences

**Positive**
- No second scheduler; one place to reason about concurrency.
- Restart re-arm is reused.

**Negative**
- The scheduler gains a second strategy and grows.

**Neutral**
- Other runners could use the same decision later behind a capability flag.

## Links

- Spec: [spec](../spec.md)
- SAD: [sad](../sad.md) §4
