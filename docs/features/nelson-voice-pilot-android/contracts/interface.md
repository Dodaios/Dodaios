# Interface contract (proposed, additive)

Existing routes and tool policy remain source of truth. Names below are proposed; confirm route registration and collisions before implementation. Do not add a second chat/approval engine.

## Voice / desktop internal

- SpeakerHint resolve(turn_id, device_id, generation, transient_pcm, permitted_profile_scope) -> outcome, optional profile_id, reason, model_version. Unknown/ambiguous/unavailable => no profile. No confidence-bearing authorization claim.
- PilotCommand v1: discriminated union {open_app(app_id), click(target_id), type_text(text), key(allowlisted_combo), scroll(direction, bounded_steps), wait(bounded_ms), finish(summary)}. Every operation includes operation_id, session_id, device_id, observation_id, generation, deadline, args. Strict bounds and reject unknown fields. No shell, scripts, eval, arbitrary path or URL navigation by default; existing policy for explicitly supported URL actions.
- Model stream: UTF-8 line-delimited JSON, <= 4 KiB per line, <= 32 actions/session, 60 s idle, 5 min max provisional; reject partial/invalid lines, no hidden repair. Observation snapshot scoped to foreground handle/package, frame/node generation, expiry, capability. Reobserve after UI change. Human takeover invalidates lease.
- Android local command union: open_app(allowlisted package), media(play/pause/next/previous), volume(set bounded 0..100), flashlight(on/off), alarm/timer(valid bounded time/duration). Android Pilot union: click, scroll, type_text, back, stop with node generation. Native OS result verified or uncertain; never accept model's assertion as proof.

## Auth and transport

Owner routes require existing authenticated owner session, CSRF/origin enforcement; native routes use per-device short-lived scoped bearer over trusted HTTPS plus device proof where required. Pair challenge single-use, five-minute TTL, hashed server-side, attempt limits; QR contains origin/challenge only, not control key. Proposed access token 15 min, renewable rotating device credential max 7 days with 24h idle expiry; exact lifetimes reviewed before release. Refresh rotation and revoke must be atomic; device key held in Android Keystore. Never broaden PWA scopes. Rate/size limits before parsing; no remote raw audio upload unless explicit configured route/consent and authenticated scope. No cloud speaker templates.

## HTTP mapping

See [OpenAPI](openapi.yaml) and [events](events.md). Mutations require UUID Idempotency-Key, request digest includes principal/scope/target/generation/arguments; same digest returns stored receipt, changed digest 409. Approval must use authenticated existing flow or local on-device confirmation, exact args and generation; no voice yes bypass. Errors: 400 INVALID_INPUT; 401 AUTH_REQUIRED/DEVICE_REVOKED; 403 SCOPE_DENIED/PROTECTED_SURFACE; 409 STALE_OBSERVATION/IDEMPOTENCY_CONFLICT/BUSY; 410 CHALLENGE_EXPIRED; 429 RATE_LIMIT; 503 MODEL_UNAVAILABLE; 504 DEADLINE. Error messages redact sensitive fields; unsupported capability explicit. No retries of unknown effects; GET receipt for reconciliation.
