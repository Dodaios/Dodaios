---
status: Accepted
owner: "GVRO"
reviewers: ["Tech Lead"]
updated_at: "2026-12-13"
feature_size: "M"
ticket: "owner request 2026-12-12"
---

# 0004 — Persist retry state on the record and reconcile before resending

- **Status:** Accepted
- **Date:** 2026-12-13
- **Deciders:** GVRO

## Context

The app can close at any moment, including between sending a try and learning its result. Resending
blindly could duplicate work in Devin's queue (AC-08).

## Decision drivers

- Spec AC-08: restart-proof, no duplicate; first try ≤ 30 s after boot.
- Spec §6: try counter must survive restart.
- Storage rule: config and DB writes only through the existing stores.

## Considered options

1. **Retry state in one JSON column on the pending record, with a 'send in doubt' marker cleared on confirmation.**
2. **Keep state in memory** and restart from zero.
3. **Several columns** for count, next try and messages.

## Decision outcome

**Chosen:** Option 1. One additive column keeps the migration trivial and the allow-list change small; the marker lets boot ask Devin what happened before sending again.

## Consequences

**Positive**
- Count and carried messages survive restarts.
- No duplicate continuation after a crash.

**Negative**
- JSON in a column is not queryable by SQL.

**Neutral**
- Adding fields later needs no migration.

## Links

- Spec: [spec](../spec.md)
- SAD: [sad](../sad.md) §4
