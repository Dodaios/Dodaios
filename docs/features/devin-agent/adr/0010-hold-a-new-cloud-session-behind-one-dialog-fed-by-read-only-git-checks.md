---
status: Accepted
owner: "GVRO"
reviewers: ["Tech Lead", "Security Lead"]
updated_at: "2026-11-28"
feature_size: "L"
ticket: "none"
---

# 0010 — Hold a new cloud session behind one dialog fed by read-only git checks

- **Status:** Accepted
- **Date:** 2026-11-28
- **Deciders:** GVRO (owner) with the agent, during the design walk on 2026-11-28

## Context

Before a new cloud session starts, the person must hear about unpushed changes, a missing remote or folder, and local history that would go to the cloud, and choose. Several conditions can hold at once.

## Decision drivers

- Spec AC-09, AC-11c, AC-18b.
- Spec §6.1: local data reaches the cloud only after the person chooses.

## Considered options

1. **One dialog per send that lists every condition that holds**, fed by read-only git commands run in the thread folder (status, upstream, ahead count) and the thread's stored consent; the answer is stored per thread.
2. **The same dialog, with a fetch from the remote before the checks** — an exact ahead count, at the cost of network access and a delay on every new cloud session.

## Decision outcome

**Chosen:** One dialog fed by read-only checks. It keeps one interruption per send and never writes to the repository.

## Consequences

**Positive**
- The checks reuse git and never fetch, so they cost no network or credit.

**Negative**
- The ahead count is against the last fetched remote state, which can be stale; the dialog says what it compared against. A missing upstream branch is still detected without a fetch.

**Neutral**
- A message to a session that already works skips the new-session conditions and asks only about new local turns.

## Links

- Spec: [spec.md](../spec.md)
- SAD: [sad.md](../sad.md) §4, §6
