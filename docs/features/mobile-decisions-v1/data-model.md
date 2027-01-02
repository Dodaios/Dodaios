# Data model and consistency

Proposed additions; no migration or runtime data is changed by this SDD.

## Device grant

Extend the existing atomic `mobile/devices.json` record: `policy_version=mobile_decisions_v1`, fixed `capabilities`, `session_ids`, `credential_epoch`, `issued_at`, `expires_at`, `last_activity_at`, `revoked_at` (or retained tombstone). Store credential digests only. Missing/unknown policy versions have no decision authority. Session IDs must exist at pairing; deletion removes access, creation grants none. Epoch changes invalidate old code/grants. A phone cannot edit this record.

Existing records are not silently converted. Trusted desktop offers revoke/re-pair. Migration writes preserve existing bytes in a protected local backup until verified; never log tokens/endpoints. Restricted-mode rollback revokes all mobile credentials before an older permissive binary can run, or leaves mobile ingress disabled. An old binary must not read an active restricted token as an unrestricted legacy grant.

## Decision ledger

Use the existing chat persistence database and its normal schema/version/migration discipline; stage migration only after T1/T4 inspect that store. No second conversation-history store and no invented file-number allocation in this SDD.

| Record | Fields / constraints |
|---|---|
| decision | opaque ID, installation-local session ID, source kind/ID, semantic revision, state, expiry, capability snapshot; unique source identity plus generation |
| receipt | opaque ID, device ID+epoch, operation ID, decision ID+revision, canonical payload digest, accepted time, outcome, dispatch state; unique `(device_id, credential_epoch, operation_id)` |
| dispatch intent | receipt ID, adapter decision identity, state `ready/dispatching/acknowledged/uncertain/expired`; no separate copy of credentials |

Reservation transaction checks pending revision, persists receipt and intent together. State-changing desktop adapters use the same coordinator, not a parallel in-memory-only path. Async waiting/network calls occur outside database transactions. Lock ordering: grant/revocation coordinator, then decision lock, then database transaction. Single active writer per data directory; unsupported multi-process mode refuses mobile decision activation.

Once acknowledged, the original receipt survives retry. Operation-ID reuse with a different canonical payload is a conflict. Receipt access is limited to its device and enrolled session. Grant revocation stops receipt reads too. Retain receipts while their grants can be used, plus seven days; purge with an indexed bounded cleanup outside boot. Expired historical decisions never become pending after cleanup. Proposed limits: page size 50 (maximum 100), 100 enrolled sessions/device, 20 questions/card, 20,000 text characters/card, 64 KiB submission, 64 KiB preview; larger/unsafe previews require desktop review instead of truncating essential content.

## Revision rules

Bind revision to session, source identity, generation, full questions/options/answer state, or exact action/tool/arguments/target and available once options. Changing any relevant content invalidates the displayed revision. Do not send raw hashes of secrets to the phone; issue an opaque revision reference backed by server state. Sort only semantically unordered fields when computing internal payload digests.

## Delivery semantics

Accepted decision and completed external action are separate. Recovery converts interrupted `dispatching` to `uncertain`, obtains authoritative adapter state where supported, and otherwise requires desktop intervention. No promise of automatic completion after a crash. Live waiters absent after restart are expired. Persisted deferred cards are eligible only when the shared adapter can reconstruct and validate their current state.

On restart, reserved `ready` intents become expired/desktop-required rather than a delayed execution queue. A new desktop-reviewed source decision is required to proceed. Receipt and operation lookups enforce the original device epoch as well as current authorization. Operation lookup is read-only and returns authoritative not-found for that epoch, never starts a dispatch. Action edits, cancellation and expiry must participate in coordinator serialization; adapters must deliver the captured immutable identity or reject via compare-and-set.
