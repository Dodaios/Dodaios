---
status: Accepted
owner: "GVRO"
reviewers: ["Tech Lead"]
updated_at: "2026-12-13"
feature_size: "M"
ticket: "owner request 2026-12-12"
---

# 0004 — Pick the account with the most short-window allowance left

- **Status:** Accepted
- **Date:** 2026-12-13
- **Deciders:** GVRO

## Context

A provider can have several signed-in accounts, and the row shows and uses one (owner answer 2026-12-12:
most short-window allowance left). Ties and unknown readings need a fixed rule or two devices would disagree.

## Decision drivers

- Spec AC-01/AC-02: one row per provider, '+N accounts' note.
- Owner decision 2026-12-12: 'Maior cota curta'.
- Two viewers of the same card must see the same account.

## Considered options

1. **Known reading beats unknown; then most short-window left; ties by weekly left; then stable account order.**
2. **Always the active account.**
3. **One row per account.**

## Decision outcome

**Chosen:** Option 1, as a pure function so it is tested without any network and gives the same answer everywhere.

## Consequences

**Positive**
- Deterministic across devices and restarts.
- Matches the owner's stated priority.

**Negative**
- An account with a tight weekly window can be picked over a roomier weekly one.

**Neutral**
- Changing the priority later is a one-function change.

## Links

- Spec: [spec](../spec.md)
- SAD: [sad](../sad.md) §4
