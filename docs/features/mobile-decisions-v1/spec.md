---
status: Draft
owner: Fork maintainer
reviewers: [Technical reviewer, Security reviewer]
updated_at: 2026-12-05
feature_size: M
---

# Spec — restricted mobile decisions V1

Inputs: [glossary](CONTEXT.md), [upstream evidence](upstream.md), and the owner's conversation on 2026-12-05. This delivery specifies future work; it does not implement or deploy the feature.

## 1. Context

The owner is frequently away from the computer running Dodaios. Existing work pauses for questions and permissions. The owner wants to respond from a phone with a deliberately limited scope of authority.

The existing phone companion supports notifications and approvals, but questions remain desktop-only and phone credentials also permit new messages and voice notes. Upstream authentication improvements are underway. The fork should complement them instead of creating another authentication system.

V1 is a restricted decision inbox: receive a generic notification, inspect a pending question or exact action, and answer or allow/deny once. The computer remains the executor. Internal continuations of existing work are permitted; free-standing phone prompts are not.

The owner explicitly corrected an earlier suggestion to exclude approvals: individual approvals belong in V1. Numeric security defaults and enrollment UX below are engineering proposals, not invented owner approvals.

## 2. Goals

- Unblock eligible existing conversations remotely with adequate decision context.
- Limit each paired phone to explicit decision permissions and enrolled conversations.
- Preserve authoritative state across retries, concurrent desktop responses and restarts.

## 3. Non-goals

- Starting conversations, sending free-standing prompts or voice notes from the phone.
- Standing permissions, global autonomy changes, credential entry or remote desktop control.
- Buying infrastructure, enrolling accounts, exposing a public listener or relocating execution from the owner's computer.
- Guaranteeing push delivery while offline or inventing support for unavailable execution capabilities.

## 4. User stories

### US-01: Pair a restricted phone
**As a** owner
**I want** to enroll a phone and select existing conversations from the trusted desktop
**So that** the phone receives only the authority I intend.

### US-02: Discover pending decisions
**As a** owner
**I want** generic notifications and a current decision inbox
**So that** I know when work needs me without exposing conversation content on the lock screen.

### US-03: Answer an existing question
**As a** owner
**I want** to review and answer every required part of an eligible question
**So that** existing work continues with my actual choices.

### US-04: Decide one action
**As a** owner
**I want** to inspect the exact action and allow or deny it once
**So that** work can continue without granting future permissions.

### US-05: Recover uncertain delivery
**As a** owner
**I want** to distinguish accepted, stale and unconfirmed responses
**So that** a lost connection never silently repeats a decision or reports false success.

### US-06: Revoke remote authority
**As a** owner
**I want** to revoke a lost phone and see honest connection and capability limits
**So that** inaccessible or unsupported work stays protected and recoverable.

## 5. Acceptance criteria

### AC-01 (US-01) — happy path
**Given** the owner at the trusted desktop and an unpaired phone
**When** the owner selects existing conversations and completes short-lived, single-use pairing
**Then** the phone shows its permitted conversations and decision-only authority and cannot expand either itself.

### AC-02 (US-01) — authorization
**Given** a restricted or legacy phone credential
**When** it attempts a new prompt, voice note, settings change, standing permission, credential entry or access to an unenrolled conversation
**Then** the server denies the attempt without starting work or revealing that conversation, even if the interface is bypassed.

### AC-03 (US-02) — happy path
**Given** notifications are enabled and an eligible conversation needs the owner
**When** attention changes to a pending decision
**Then** the phone receives a generic notification when delivery is available, and opening it loads current authorized state without authorizing anything.

### AC-04 (US-03) — happy path
**Given** an open question in an enrolled conversation
**When** the owner selects single or multiple options, or supplies text where permitted, reviews every required answer and explicitly submits
**Then** answers are recorded against that question and existing work continues; typing alone and recommended choices never submit answers.

### AC-05 (US-03) — error path
**Given** an open question with required answers or constrained choices
**When** a submission is incomplete, contains an unknown choice or supplies text where prohibited
**Then** invalid fields are identified, the question stays open and nothing resumes.

### AC-06 (US-04) — happy path
**Given** a current action with sufficient review context and one-time decision support
**When** the owner reviews the action, target, consequences and relevant parameters and explicitly allows or denies once
**Then** the decision applies only to that action and appears on both phone and desktop.

### AC-07 (US-04) — domain invariant
**Given** an approval whose action changed, expired, requires a permanent grant or lacks sufficient safe context
**When** the owner tries to decide it remotely
**Then** execution stays blocked and the phone explains that fresh review or desktop action is required; no wider permission is substituted.

### AC-08 (US-05) — cross-context
**Given** the same pending decision is visible on phone and desktop
**When** both submit or the phone repeats a submission after a connection failure
**Then** at most one decision takes effect, the same accepted submission returns the same result, and conflicting or stale submissions cannot resume work again.

### AC-09 (US-05) — error path
**Given** connectivity is lost or the computer restarts while a response is being delivered
**When** the phone reconnects
**Then** it reconciles authoritative state, distinguishes accepted from unconfirmed delivery and never queues an approval for automatic execution later.

### AC-10 (US-06) — authorization
**Given** a phone is revoked or its authorization expires
**When** it next reads or submits, including an in-flight submission not yet committed
**Then** access is denied, no new decision takes effect after revocation commits, and the phone clears sensitive cached views when it learns of revocation.

### AC-11 (US-06) — cross-context
**Given** an existing conversation uses any supported execution backend
**When** a decision is shown remotely
**Then** controls follow the backend's actual capabilities; unsupported decisions stay visible as desktop-required without a provider-specific bypass.

### AC-12 (US-02, US-06) — error path
**Given** push permission is denied, delivery fails or the computer is unavailable
**When** the owner opens the phone interface
**Then** notification or connection status is explicit, manual refresh works while connected and old snapshots are never represented as current.

### AC-13 (US-01, US-06) — domain invariant
**Given** older paired phones or a disabled feature
**When** restricted mode is activated or rolled back
**Then** older credentials never silently gain enrolled-session access or regain broad mobile authority; the desktop offers explicit re-pairing or revocation.

### AC-14 (US-02, US-04) — authorization
**Given** a notification, message or action parameter contains sensitive or adversarial content
**When** it is displayed remotely
**Then** notifications reveal no content and detail views treat supplied text as data; unsafe previews and credential requests remain desktop-required.

## 6. Non-functional requirements

| ID | Target | Measurement |
|---|---|---|
| NFR-01 | Zero unauthorized successes across method, route, session and mixed-credential cases | Real security middleware integration tests with fake execution |
| NFR-02 | Zero extra resumptions in duplicate, conflict, restart and lost-response scenarios | Durable receipts and fake invocation counters |
| NFR-03 | Connected inbox updates within 10 seconds; acknowledgement p95 <= 2 seconds on a local synthetic 100-pending-item fixture, excluding execution/network transit | Timed integration/browser fixture; push latency reported, not guaranteed |
| NFR-04 | Pairing <= 5 minutes and one redemption; proposed grant <= 7 days absolute and <= 24 hours idle, enforced server-side | Fake-clock tests; renewal only from trusted desktop |
| NFR-05 | Zero prompt/answer/action text, credentials or push endpoints in audit logs or default notification payloads | Sentinel scan of synthetic captured logs and payloads |
| NFR-06 | All five existing locales; no horizontal overflow at 320px/390px; controls >= 44px | Locale checks, keyboard/accessibility and viewport tests |
| NFR-07 | No new boot-critical work or mandatory network dependency for base boot | Existing bootstrap/headless contracts on supported operating systems |

### 6.1 Security and privacy

Threats: stolen credentials, hostile sites, prompts disguised as answers, identifier substitution, stale approvals, notification leakage and proxies misclassifying remote callers as local. Authorization is independent of hidden buttons and network membership. Free text is untrusted question input, not an escape from action policy.

Previews must match the executed action. If redaction conceals information needed for consent, require desktop review. A notification is never an approval. Revocation cannot undo an already committed action; the interface must say so.

## 7. Success measures

- Every acceptance criterion has a named test and task before implementation starts.
- A synthetic pair/notify/answer/approve/deny journey has zero extra resumptions and zero accepted new prompts.
- A separately recorded real-phone external-network journey passes before remote readiness is declared. No paid agent turn is required.

## 8. Open questions and assumptions

No unresolved product-scope question blocks authoring this SDD. Approvals are included and new prompts are excluded by owner instruction.

| Item | Proposed default or unresolved fact | Owner | Due / impact |
|---|---|---|---|
| A-01 | Explicit existing conversations, current desktop conversation preselected; future conversations are not silently enrolled | Technical lead | Implementation UX; expansion requires desktop action |
| A-02 | Seven-day absolute and one-day idle grant expiry | Security reviewer | Before enabling remote access; engineering proposal |
| OQ-01 | Actual phone OS/browser and private-network provider/account | Fork maintainer | Before real-device deployment; no spending/account changes authorized here |
| OQ-02 | Accepted upstream security revision and failed CI disposition | Implementer | T1, before dependent runtime code lands |

## 9. Scope record

- Reused prior discussion; preserved the correction including approvals.
- This delivery is a fork SDD; all implementation tasks remain unstarted.
- Size M / standard: new decision API, durable receipts and cross-surface authorization dominate despite reuse.
