# ADR-0002 — durable receipts and conservative uncertain dispatch

Status: Proposed
Date: 2026-12-05

## Context

Live waiters, deferred cards, event writes and runner continuation are not one atomic transaction. A phone can retry after a lost response, while the desktop can answer concurrently. Some adapters cannot prove an external decision was delivered once after a crash.

## Decision

Use a shared desktop/mobile decision coordinator with transactional decision reservation, durable receipts, semantic revisions and a unique operation key. Persist dispatch intent before touching the runtime. Reconcile uncertain delivery; never automatically resend without a backend idempotency contract. Server revocation and decision commit share a serialization boundary under the single-writer app invariant.

## Alternatives and consequences

- Frontend button disabling does not protect retries or the desktop race: rejected.
- In-memory deduplication loses state on restart: rejected.
- Claiming exactly-once external execution from a database receipt alone is false: rejected.
- Conservative recovery can require desktop intervention after a crash. This is preferable to executing twice. Live waiters lost at restart become expired unless an adapter proves reconstruction is safe.

The owner-approved absence of new prompts still permits internal continuation tied to an accepted question/approval. Arbitrary supplied text may never replace that bounded continuation.
