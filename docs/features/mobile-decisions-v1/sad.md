---
status: Draft
updated_at: 2026-12-05
feature_size: M
target_surfaces: [backend-service, web-frontend]
---

# Software architecture — mobile decisions V1

## 1. Introduction and goals

Implement [spec.md](spec.md) by extending the existing companion. The phone is an authenticated decision surface, not an executor. Reuse shared question/approval semantics across supported runners. Goals: bounded authority, honest delivery state and no new free-standing prompts.

## 2. Constraints

Work in isolated fork worktrees; never change or launch a branch in the owner's main app. No paid inference for tests. Windows/macOS/Linux and headless base boot remain supported. English source/docs, all existing locales in product UI. No boot-critical initialization, raw config writes, new secret files, or provider-specific UI switches. Reconcile [upstream.md](upstream.md) before implementation.

## 3. Context and scope

```mermaid
C4Context
    Person(owner, "Owner", "Pairs on desktop; decides on phone")
    System(app, "Dodaios on the owner's computer", "Authoritative decisions and execution")
    System_Ext(network, "Private network and HTTPS ingress", "Authenticated device connectivity")
    System_Ext(push, "Browser push service", "Generic notification delivery")
    Rel(owner, network, "Uses enrolled phone")
    Rel(network, app, "HTTPS requests; no administrative exposure")
    Rel(app, push, "Encrypted generic notification")
    Rel(push, owner, "Signals pending attention")
```

Trust boundaries: phone-to-ingress, ingress-to-app, mobile principal-to-shared domain, domain-to-runner. Network membership never grants application permission. Push delivery uses the browser platform's service; no hosted chat/history service is added.

## 4. Solution strategy

Keep `/m/` as an installable web frontend and use cookie authentication compatible with the reviewed #2282 solution. New explicit `mobile_decisions_v1` grants contain session allowlists and decision capabilities. Reject legacy unscoped credentials from decision routes; in the restricted fork V1, deny all phone credentials on general message/audio routes. Desktop functionality is unchanged.

Add a dedicated server projection for authorized pending decisions instead of the truncated mobile timeline. Use opaque decision IDs and revisions. Add a shared decision coordinator so desktop and mobile contend on the same authoritative state. [ADR-0001](adr/0001-reuse-restricted-companion.md) and [ADR-0002](adr/0002-decision-consistency.md) are proposed engineering decisions.

## 5. Building blocks

```mermaid
C4Container
    Person(owner, "Owner")
    System_Boundary(host, "Owner's computer") {
        Container(web, "Desktop and mobile UI", "Existing web frontend", "Enrollment and decision cards")
        Container(api, "Application API", "Existing Python server", "Authentication, scopes, projections, decisions")
        ContainerDb(store, "Local persistence", "Existing event store plus decision ledger", "Decisions, receipts and dispatch state")
        Container(runners, "Runner adapters", "Shared protocol and ACP", "Capability-bound continuations")
    }
    Rel(owner, web, "Pairs and decides", "HTTPS remotely")
    Rel(web, api, "Reads and submits")
    Rel(api, store, "Authoritative compare-and-set")
    Rel(api, runners, "Dispatches once-compatible decisions")
```

| Component | Responsibility / likely files |
|---|---|
| Device grant service | Extend `mobile/devices.py` with policy version, scopes, enrolled sessions, expiry and credential epoch; desktop-only enrollment |
| Mobile boundary | `ui/web/surface_security.py` plus shared route dependency; mobile credential precedence cannot fall through to local-open/admin authority |
| Pending projection | New `mobile/decisions.py`; query authoritative live and deferred sources, not just the last 160 events |
| Decision coordinator | Shared `agent_chat` service boundary used by desktop and mobile; receipt CAS, authorization recheck, runtime dispatch |
| Runner capabilities | `agent_chat/runner_cli/plans.py`, shared runtime contract and `agent_runtimes/acp.py`; derive once-options from real adapter support |
| Phone UI | Existing `frontend/src/mobile/*`; inbox/detail/review/result screens, no composer or microphone |
| Notifications | `mobile/notify.py` and `webpush.py`; scope-filter, generic payload, validate subscriptions and redact logs |

## 6. Runtime view

### Enrollment and reads

Authenticated desktop chooses existing sessions (current session preselected). Grant scopes are fixed to pending-read, answer, approve-once/deny-once and self notification/revoke operations. Single-use code binds that exact grant snapshot. Phone redemption requires HTTPS in restricted mode even on LAN. Server issues a Secure/HttpOnly/SameSite cookie and stores only credential digests. Phone cannot mint codes, enroll sessions or renew its grant. Every read checks expiry and enrollment; unknown and unenrolled IDs share the same public error.

### Questions and approvals

1. Read complete authoritative question specs or an exact-action preview, source session, revision, expiry and capability flags. Historical events without a live or safely reconstructible pending decision are not actionable.
2. Phone collects only schema-permitted answers, explicitly reviews, then submits an operation ID and revision. No autosubmit, general chat fallback, approval-rule payload or argument editing.
3. Coordinator authenticates and validates payload shape, then takes the grant lock followed by the shared decision lock. Inside that boundary revalidate device epoch/expiry/session membership, current pending state, semantic revision, decision expiry and actual once-capabilities immediately before reservation. Desktop resolution, action edits and cancellation use the same coordinator.
4. Recheck grant under the common revocation/commit serialization boundary. In one persistence transaction reserve the decision and persist a unique receipt with payload digest and dispatch intent. Reuse the existing store migration mechanism; do not introduce a second history database.
5. Dispatch through the capability-aware adapter using the captured immutable action identity/arguments, or an adapter compare-and-set which rejects any changed identity, cancellation or expiry before delivery. Never resolve the receipt against a mutable current card. If the adapter cannot enforce this binding, return desktop-required without delivery. Live questions reuse whole-card `submit_questions`; deferred questions use the validated card path, never arbitrary `send` content. Internal continuation from a validated card is allowed. ACP must select an actual allow-once/reject-once option; no allow-always/reject-always fallback.
6. Persist the result and audit identifiers. UI distinguishes accepted, dispatched, completed, stale and unconfirmed. A decision receipt does not assert the external action completed.

### Races, restart and uncertain dispatch

Unique decision identity and revision serialize all writers, including desktop. Same operation ID plus same canonical payload returns its original receipt; a different payload for that ID conflicts. A different operation targeting a resolved revision cannot dispatch again.

Persist `dispatching` before calling a runner. If the process dies between delivery and acknowledgement, mark it uncertain on recovery and never automatically resend to a backend without an idempotent decision-ID contract. Reconcile via runtime state if supported; otherwise show desktop-required. A reserved `ready` intent surviving restart is marked expired/desktop-required and is never automatically dispatched; a new desktop-reviewed decision is required. Read-only lookup by authenticated device epoch and client operation ID recovers receipts when the first response was lost. A durable receipt by itself does not make an external side effect exactly-once. Prefer leaving work blocked over duplicate execution. No background-sync queue of approvals.

### Revocation

Enrollment, grant mutation, decision commit and revocation share one application-level coordinator lock with a defined lock order (grant lock then decision lock). Single authoritative app process is the deployment invariant; refuse unsupported multi-writer operation. Persist revocation before success is reported; recheck under the lock at commit. Already committed actions may finish. Clear phone in-memory views on logout, expiry, authentication error or revocation discovery; offline local logout is not confirmed server revocation.

Detailed schemas: [API](contracts/openapi.yaml), [data model](data-model.md), [events](contracts/events.md). Behavior traces: [sequences](sequences.md).

## 7. Deployment view

Recommended topology is private device network plus HTTPS ingress on the same PC and loopback backend, with the app's browser login lock enabled. No router port forwarding/public listener. Ingress exposes only mobile assets, redemption, narrowly scoped decision/self-service routes; management and general mobile send/audio routes are denied. Preserve/validate Host and Origin; trust forwarding metadata only from the configured ingress, strip client-supplied forwarding headers, and avoid raw TCP relays that turn remote traffic into local-open access.

An existing private-network HTTPS service is a candidate, not a provisioned dependency. Provider/account and actual handset remain OQ-01. Enrollment must generate the configured HTTPS mobile origin rather than an unusable LAN-only QR URL. Desktop setup UI must report origin/certificate/reachability failures without requiring shell repair. Keys stay on the host through the secret service; no automatic account installation or cloud spending.

App and PC must be running. Push receipt may work while the private connection is inactive; opening details still needs that connection. An offline computer cannot accept a decision. No guarantee of background mobile execution is made.

## 8. Cross-cutting concepts

- Deny by default at middleware, mobile route dependency and shared service. Mixed mobile/admin cookies must not widen a mobile request's effective principal.
- Session binding comes from server lookup and stored grant, not a trusted session ID in the body.
- Cookie protection follows #2282 but strict HTTPS and server-side grant expiry are additional V1 requirements. Cookie lifetime alone is insufficient.
- Strict content security policy and escaped text. No model HTML, external scripts, arbitrary URL fetch or execution from cards. Push subscription endpoint validation retains upstream SSRF protections.
- Cache only static shell assets; API responses `no-store`, no decision details in service-worker cache, localStorage or notification body. Refresh after visibility changes.
- Audit device/decision/session opaque IDs, outcome, correlation and timing only. User-facing errors are localized and sanitized.
- Per-device rate limits for reads/submissions, bounded pagination, answer/preview sizes; proposed defaults are specified in the contract/data model.

## 9. Architecture decisions

ADR-0001 chooses existing companion plus restricted grants. ADR-0002 chooses durable receipt/state coordination with conservative uncertain-dispatch recovery. Both are proposed; no merge or deployment approval is manufactured. Scope decisions are already owner-confirmed.

## 10. Quality requirements

Use spec NFR-01..07 and [test-plan.md](test-plan.md). At-most-once decisions, no permission escalation and truthful pending state take priority over automatic recovery. Measure read/ack latency separately from push and execution. No desktop bundle rebuild is evidence of a real phone journey.

## 11. Risks and hard rules

| Risk | Mitigation | Owner / due |
|---|---|---|
| R1 stale #2282 or fork conflicts | Verify pinned diff/CI and split unrelated work | Implementer / T1 |
| R2 permanent ACP fallback | Explicit once-only capability and negative tests | Runtime maintainer / T6 |
| R3 duplicate continuation after crash | Durable dispatch states, never blind replay | Backend implementer / T4 |
| R4 hidden non-lead pending card | Authorized multi-session pending projection | Backend implementer / T3 |
| R5 proxy local-open bypass | Login lock, explicit ingress trust, mixed-credential tests | Security reviewer / T9 |
| R6 unsupported phone push | Capability display and manual refresh; actual-device evidence | Acceptance owner / T11 |
| R7 historical card resurrected | Live/deferred adapter validation, no event-tail authority | Backend implementer / T3 |

Hard rules: no free-standing phone prompts; no permanent permission fallback; no execution on notification receipt; no unreviewed upstream integration; no claim of remote readiness before real-device evidence; no paid probes without explicit authorization.

## 12. Glossary

Canonical terms are in [CONTEXT.md](CONTEXT.md). In particular, a receipt means decision acceptance, not completed execution, and a continuation is not a free-standing prompt.
