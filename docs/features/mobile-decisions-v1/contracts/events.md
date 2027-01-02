# Events and mobile authority

The existing question/approval events and attention bus remain the source adapters. No second conversation stream. The proposed coordinator emits a persisted receipt and normal domain-resolution events after committing; notifications contain only a generic localized title/body, an opaque notification identifier and fixed `/m/` navigation. No decision action, credential, session title, path, prompt or answer travels in push payloads.

Deduplicate notification per device + decision revision; preserve current 90-second throttle. Filter enrollment, capability and current pending state before sending, recheck revocation before delivery, and drop dead subscriptions. Push arrival only prompts an authenticated refresh; forged or replayed notification payloads can never submit a decision. Browser service-worker notification clicks only navigate.

## Retained self-service routes

The restricted grant allows `GET /api/mobile/app/me`, `POST /api/mobile/app/unpair`, push-key read, self subscription PUT/DELETE and push test, subject to HTTPS/Origin/authentication. It does not allow the legacy lead timeline, message or voice-note routes, any admin/control route, pairing-code creation, device management or a socket. The projection replaces broad timeline reads. Unknown routes/methods default deny.

Desktop `POST /api/mobile/pair/code` must accept a validated existing `session_ids` selection and bind the fixed V1 capabilities to the single-use code. Public redemption is rate limited and exchanges that code over HTTPS for the reviewed cookie. Missing/invalid sessions fail before code issuance. Existing desktop management retains its current authentication checks; never accept phone credentials there.

## Retry contract

The phone keeps operation IDs only in page memory while submitting. After a network error it first refreshes authoritative pending state and the read-only `/api/mobile/app/operations/{operation_id}` lookup, followed by any known receipt; it may repeat the same operation/payload only through an explicit user retry. It never background-syncs an approval. A reload loses the draft/operation state and starts from fresh pending state; already resolved decisions cannot be dispatched by a newly generated operation ID.

Proposed rate limits: 60 reads/minute/device, 10 submissions/minute/device, 5 push tests/hour/device; pair redemption additionally retains bounded failed-code attempts and ingress throttling. Return Retry-After without exposing credential validity. Limits are configuration-free internal constants initially, tested with a fake clock.

After reload loses the operation ID, an empty pending list is not proof that this phone response was accepted: it may have been resolved elsewhere or expired. Show the authoritative terminal state when available, otherwise say the previous response outcome is unconfirmed and requires desktop inspection. Never infer success from absence.
