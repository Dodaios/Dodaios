---
status: Accepted
owner: "GVRO"
reviewers: ["Tech Lead"]
updated_at: "2026-12-13"
feature_size: "M"
ticket: "owner request 2026-12-12"
---

# 0002 — Resend for real and classify each outcome

- **Status:** Accepted
- **Date:** 2026-12-13
- **Deciders:** GVRO

## Context

Devin does not publish a reset time or a queue position. The only honest probe is sending the
continuation (owner answer 2026-12-12: resend the message). Each send ends in one of a few ways.

## Decision drivers

- Spec AC-02/AC-09: retry until it goes through; stop with a reason on any other failure.
- Spec AC-10: only the same Devin account and entry.
- The real 'queued' message was never captured.

## Considered options

1. **Resend, then classify as accepted, queued, quota-refused, or other.** Only quota-refused loops.
2. **Probe the quota first** and send only when it is back.
3. **Treat every failure as retryable.**

## Decision outcome

**Chosen:** Option 1. Probing needs a quota reader Devin does not expose; retrying everything would spin forever on a sign-in error. Unknown failure text stops with a reason rather than looping.

## Consequences

**Positive**
- Sign-in, folder-trust and not-installed errors stop at once with a reason.
- Classification is a pure function with fixtures.

**Negative**
- A quota phrase we do not recognise stops the retry until a fixture is added.

**Neutral**
- Queued counts as in flight, so no resend while Devin holds the request.

## Links

- Spec: [spec](../spec.md)
- SAD: [sad](../sad.md) §4
