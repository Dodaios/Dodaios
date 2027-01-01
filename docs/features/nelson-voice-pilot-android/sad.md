---
status: Draft
feature_size: XL
target_surfaces: [backend-service, desktop-ui, mobile-app]
reflects_commit: "6288430ae350ae5c8ac846079c33c3066a10b20c"
---
# SAD — Nelson voice identity, incremental Pilot and native Android

## 1. Introduction and goals

Implement the three epics in [spec](spec.md) with privacy, reliable operation and predictable resource use as primary quality attributes. One shared execution contract; no duplicate brain or desktop driver.

## 2. Constraints

Existing repo instructions: isolated worktrees, English artifacts, config writes through config_writer, secret access through existing abstraction, lazy optional dependencies, no weakened checks, platform parity, no production app testing or real credentials in CI. Native Android app is opt-in and independent of the restricted PWA. No direct main commits. Use existing provider selection, UI design system and permission framework.

## 3. Context and scope (C4 L1)

```mermaid
flowchart LR
  O[Authenticated owner] --> D[DodaiOS desktop]
  H[Consenting speaker] --> D
  P[Paired Android phone] <-->|Scoped HTTPS| D
  D --> OS[Desktop OS]
  P --> A[Android OS APIs]
  D --> L[Configured local or remote model]
  D --> S[(Local encrypted data)]
```

Trust boundaries: device/session authentication separate from speaker identity; external app UI and LLM output untrusted; native OS actuator privileged; only explicitly authorized surfaces are exposed. Model provider receives minimum redacted context, never biometrics.

## 4. Solution strategy

Desktop Settings and current voice/chat surface reuse existing components. Backend Python: optional ONNX worker, identity policy and encrypted store, incremental parser/adapter to POAV, isolated native-device scope. Mobile: Kotlin/Compose native app (new proposed directory android/nelson-companion), Android Keystore, scoped HTTPS client, foreground speech and AccessibilityService. Avoid Tauri/Rust duplicate stack for initial companion; reuse mobile API concepts, not broad shared keys. Default off, additive contracts and staged flags. Independent epics share operation identity, risk and cancellation semantics, not a new distributed message bus.

## 5. Building block view (C4 L2)

```mermaid
flowchart TD
  V[Existing voice capture] --> I[Speaker hint resolver]
  I --> W[Lazy ONNX worker]
  I --> B[Existing brain and memory policy]
  W --> E[(Encrypted profiles)]
  B --> G[Existing authorization and approval]
  B --> P[Incremental Pilot parser]
  P --> G
  G --> C[POAV observe act verify and ledger]
  M[Native Android UI] --> T[Scoped mobile gateway]
  T --> B
  M --> N[Native command router]
  M --> A[Accessibility Pilot]
  A --> Q[On-device policy and action receipt]
  N --> Q
```

| Proposed boundary (names subject to symbol survey) | Responsibility / integration |
|---|---|
| dodaios/speech/speaker_identity/ | preprocessor, pinned model manifest, worker, enrollment, scorer, typed result; consume existing utterance PCM without a second recorder |
| dodaios/memory or existing local security store adapter | encrypted biometric store isolated from general memory, key provider, revocation tombstone; no raw clips |
| dodaios/memory/vault and recall (ADR 0006) | nullable subject reference on vault `memory` rows and `messages`; one per-turn selection rule in the vault runtime: principal rows for typed or owner turns, member rows for a member match, none for unknown; writers carry the turn's subject |
| dodaios/live and speech pipeline | apply turn-bound optional hint after VAD and before memory selection; recognize the erase-my-voice command; independent stop path |
| dodaios/cu/pilot/ | strict incremental parser, bounded stream, action mapping, session coordinator; call existing direct/engine/geometry/verify/ledger, never separate input ownership |
| existing risk/approval service | enforce authenticated scope and action digest at dispatch, expiry, single-use approval; no approval by model or speech alone |
| dodaios/mobile and ui/web native routes | separate native capability namespace and credential registry; existing PWA route guard unchanged |
| android/nelson-companion | Kotlin UI, secure transport, deterministic native command router, foreground speech, accessibility service and local stop/approval gate; no implicit system permission |
| existing event and config infrastructure | bounded typed status, flags, locale keys, redaction; no extra boot service |

## 6. Runtime view

### F1 — Enrollment and deletion (US-01)
```mermaid
sequenceDiagram
  actor Owner
  participant UI
  participant Policy
  participant Worker
  participant Store
  Owner->>UI: Explicit consent and enrollment
  UI->>Policy: Authenticated request
  alt valid scope and model ready
    UI->>Worker: Three quality-checked temporary clips
    Worker->>Store: Encrypted normalized template
    Store-->>UI: Profile receipt
  else denied or bad quality
    Policy-->>UI: Typed refusal, erase temp audio
  end
  alt owner revokes in the authenticated UI
    Owner->>UI: Revoke profile
    UI->>Store: Tombstone and erase voiceprint, invalidate hints
  else speaker says the erase-my-voice command
    Policy->>Store: Current turn matched profile P, erase P only
  end
  Store-->>UI: Receipt or deletion pending (disabled)
  Note over Store: Voiceprint only, the speaker's memory stays for the owner to review
```
### F2 — Recognition (US-02)
```mermaid
sequenceDiagram
  participant Capture
  participant Resolver
  participant Worker
  participant Brain
  Capture->>Resolver: Current turn, permitted device, transient PCM
  Resolver->>Worker: Bounded inference
  alt quality, threshold, margin, current generation valid
    Worker-->>Resolver: Candidate hint
    Resolver->>Brain: Select matched speaker's memory in the current session
  else unknown, ambiguous, revoked or unavailable
    Resolver->>Brain: No personal memory, persona only
  end
  Note over Brain: Authorization remains independent, typed turns keep the principal's memory
```
### F3 — Incremental desktop action (US-03/04)
```mermaid
sequenceDiagram
  actor Owner
  participant Pilot
  participant Policy
  participant POAV
  Owner->>Pilot: Activate and request
  Pilot->>POAV: Fresh observation and input lease
  loop bounded complete command
    Pilot->>Policy: Parsed operation plus observation generation
    alt protected action
      Policy->>Owner: Exact action preview
      Owner-->>Policy: Approve once or deny
    end
    alt valid approval and fresh generation
      Policy->>POAV: Dispatch once
      POAV-->>Pilot: Verified effect or uncertain
      Pilot->>Pilot: Discard remaining streamed lines, request next step with new observation
    else denied, stale or cancelled
      Policy-->>Pilot: No actuation, reobserve or stop
    end
  end
  Owner->>Pilot: Stop, or physical move over 8 px, click or key
  Pilot->>POAV: Invalidate generation, cancel, leave cursor in place
```
### F4 — Pair and resume (US-05)
```mermaid
sequenceDiagram
  actor Owner
  participant Desktop
  participant Phone
  participant Gateway
  Owner->>Desktop: Select scopes and subject, issue challenge for one more phone
  Desktop-->>Phone: QR challenge, LAN origin and certificate fingerprint
  Phone->>Gateway: Redeem once with device proof
  Gateway-->>Phone: Scoped expiring credential
  Phone->>Gateway: Authorized chat and receipt lookup
  alt device revoked, expired or network lost
    Gateway-->>Phone: Deny or disconnected
    Phone->>Phone: Cancel pending mutations
  end
```
### F5 — Native command and speech (US-06)
```mermaid
sequenceDiagram
  actor User
  participant App
  participant Router
  participant OS
  participant Gateway
  User->>App: Press talk or type
  App->>Router: Validated intent
  alt deterministic and allowed
    Router->>OS: Native operation
    OS-->>App: Observed result or uncertain
  else complex and authorized
    Router->>Gateway: Scoped request, desktop identifies the speaker and applies provider policy
    Gateway-->>App: Answer or explicit unavailable
  end
  Note over App,Gateway: Cloud use disclosed on the phone at pairing
```
### F6 — Android Pilot (US-07)
```mermaid
sequenceDiagram
  actor User
  participant App
  participant Policy
  participant Service
  User->>App: Explicitly start foreground Pilot
  App->>Service: Fresh bounded accessibility observation
  App->>Policy: Typed action, target and generation
  alt allowed and current
    Policy->>Service: Execute one action, verify effect
    Service-->>App: Receipt and new observation
  else protected or stale
    Policy-->>App: Denied or reobserve
  end
  User->>App: Stop, lock or background
  App->>Service: Invalidate generation, cancel
```
### F7 — Recovery (US-08)

On crash, timeout, revocation, rollback or reconnect: revoke leases first, stop new work, recover durable receipt; if dispatch occurred but verification did not, mark UNCERTAIN; never retry blindly. Emit redacted trace and actionable error. Feature off retains existing functionality. Test recovery before enabling any default.

## 7. Deployment view

Desktop existing process plus lazy optional CPU worker; model downloaded only by explicit setup to private data dir, hash pinned, no runtime network. Windows initial Pilot adapter, use existing POAV on supported macOS/Linux and refuse unsupported surfaces. Android signed debug build to disposable emulator then approved physical device; release signing out of scope. MVP phone access is local network only: HTTPS with the desktop certificate fingerprint pinned by the pairing QR code; no overlay, tunnel, public bind or Funnel. No services or hardware required for baseline startup.

## 8. Cross-cutting concepts

- State machine: OFF -> READY -> OBSERVING -> PROPOSED -> AWAITING_APPROVAL (if required) -> DISPATCHING -> VERIFYING -> VERIFIED/UNCERTAIN/DENIED/CANCELLED. Cancellation increments generation before cleanup; only one active lease per actuator; no callback after cancellation may send input.
- A receipt is recorded before dispatch; persist unknown outcome on crash, not exactly-once guarantee from OS. Re-observation/manual reconciliation only. No unsafe retry/fallback across providers or devices.
- Voiceprint: L2 normalized finite vector with pinned model version; score and top-two margin calibrated, no match on mixed/short speech. Separate authenticated context and authorization; no biometric approval. Identification runs only on the desktop, for desktop microphone, phone press-to-talk and Pilot voice audio; the threshold and margin are fixed by a release calibration. A match selects that speaker's memory only (ADR 0006); a phone's typed turns use the subject assigned at pairing; on speaker change, prior turns of another subject leave the prompt history. No automatic cross-device identity sharing outside explicit scopes.
- Pilot streaming: after any mutation the rest of the streamed plan is dropped and the model is asked again against the new observation. Human takeover is a physical pointer move over 8 px from Pilot's last position, or any physical click or key, with synthetic input filtered out; the cursor stays where the person left it.
- Allowlists: commands and apps ship in code and the owner can only narrow them; banking and security apps are always blocked; typing then Enter or any submit is a send.
- Approval: a click in the acting device's authenticated session, bound to digest, observation and a 60-second expiry; never cross-device, spoken or model-given.
- Thread/process isolation: bounded queue, monotonic deadlines, lazy worker, no sharing native inference across callers; async request loop not blocked. Stop bypasses ML/LLM. Config via existing writer; secret/key via platform secure provider; fail closed if secure storage unavailable.
- UI observation untrusted, minimized, generation-scoped; never type into passwords, OS permission dialogs, lockscreen, financial/security apps; protect against UI prompt injection and hidden controls; use existing risk policy and stronger local Android enforcement.
- Privacy: opt-in, purpose limitation, delete/export controls, no raw audio/template telemetry, no cloud biometrics, no biometric transfer to phone; audit trace with IDs and reason only. Backup tombstone/epoch prevents resurrection. Consent of each speaker required; owner cannot silently enroll visitors.

## 9. Architecture decisions

- [ADR 0001](adr/0001-local-voice-hints.md)
- [ADR 0002](adr/0002-incremental-poav.md)
- [ADR 0003](adr/0003-native-android-scope.md)
- [ADR 0004](adr/0004-persistence-and-receipts.md)
- [ADR 0005](adr/0005-foreground-and-protected-surfaces.md)
- [ADR 0006](adr/0006-per-speaker-memory.md)

## 10. Quality requirements

See NFR-01 through NFR-08 in spec. Report p50/p95, device/OS/model, sample size and failures; compare with baseline. Tests must assert real behavior rather than mock the code under test. Unit synthetic fixtures, integration temp stores and real parser/guards, emulator and physical evidence separately.

## 11. Risks and technical debt

| Risk | Severity | Mitigation / release gate |
|---|---|---|
| Voice replay or false positive | Critical | No auth by voice; unknown fallback, holdout metrics; independent approval. Accepted by the owner: a convincing imitation reaches that member's memory inside the owner's session (ADR 0006) |
| Biometric leakage/resurrection | Critical | local encryption, key custody, explicit consent, tombstone restore, log tests |
| UI prompt injection / wrong click | Critical | typed parser, current observation, deny protected surfaces, verify effect |
| Double action after network/crash | Critical | durable receipt and uncertain terminal state, no replay |
| Android accessibility abuse | Critical | off, user grants, visible foreground controls, local enforcement, no background |
| Scope creep into PWA or elder app | High | separate grant/app, negative route tests, no shared key |
| CPU/GPU and latency regression | High | lazy optional workers, baselines, no boot work, feature flags |
| License/weight distribution | High | pinned hashes, notices, independent license check before import |
| Device/OS variability | High | capability matrix, physical tests, no claims from emulator alone |

## 12. Glossary

See [CONTEXT](CONTEXT.md). Draft architecture defaults selected for planning; actual permissions, distribution, hardware evidence and final release require owner/security review.
