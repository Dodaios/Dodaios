---
status: Accepted
owner: "GVRO"
reviewers: ["Tech Lead"]
updated_at: "2026-12-13"
feature_size: "M"
ticket: "owner request 2026-12-12"
---

# 0001 — Carry the picker as a versioned block beside the legacy question spec

- **Status:** Accepted
- **Date:** 2026-12-13
- **Deciders:** GVRO

## Context

The two-step card needs per-provider rows (allowance, return times, accounts, billing) and a dependent
second step. The shared question spec allows at most 4 options and has no such data. Older clients and
the mobile timeline still render only that spec.

## Decision drivers

- Spec §5 AC-11: an older client still gets a working card.
- Spec AC-01: every runnable provider is listed, no cap.
- limit-auto-resume ADR-0001: reuse the deferred question card instead of a parallel card type.

## Considered options

1. **Versioned `limit_resume.picker` block plus the legacy `questions[0]`** in the same event.
2. **Replace the question spec** with a new event type for this card.
3. **Raise the question-spec caps** and encode providers as options.

## Decision outcome

**Chosen:** Option 1. It keeps the proven event, replay and restart path, lets old clients keep the one-step card, and carries all the data the new card needs.

## Consequences

**Positive**
- Old clients, mobile timeline and notifications keep working untouched.
- One event to replay on reopen.

**Negative**
- The payload carries the same choices twice (picker and legacy) until old clients are retired.

**Neutral**
- The block has a `version` field so a later shape can coexist.

## Links

- Spec: [spec](../spec.md)
- SAD: [sad](../sad.md) §4
