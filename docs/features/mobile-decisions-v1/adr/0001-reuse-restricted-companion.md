# ADR-0001 — reuse the companion with explicit restricted grants

Status: Proposed
Date: 2026-12-05

## Context

The owner wants notifications, answers and individual approvals without new prompts. Existing phone credentials cover more operations; #2282 changes credential transport but not these permissions.

## Decision

Reuse `/m/`, pairing and notifications, adding a versioned server-side decision-only grant with explicit existing conversation membership. No new mobile app or generic remote-control gateway. In restricted fork mode deny legacy general send/audio for every phone principal; legacy devices must re-pair for decision scopes. Desktop remains unchanged.

## Alternatives and consequences

- Hiding the composer alone leaves direct requests authorized: rejected.
- Giving the phone the desktop/control credential is too broad: rejected.
- A separate native app duplicates transport and UI: deferred.
- Reuse retains upstream compatibility but requires explicit migration, shared principal enforcement and regression coverage.

No user account or network-provider choice is settled by this ADR. Security transport follows the reviewed #2282 implementation, not an automatic merge of its current branch.
