---
status: Draft
owner: "Product owner"
reviewers: ["Design", "Tech Lead", "Privacy"]
updated_at: "2026-12-10"
feature_size: "M"
---

# Spec — assistant-avatar-motion

> [Glossary](./CONTEXT.md) · [Architecture](./sad.md) · [Validation](./test-plan.md) · [Implementation slices](./tasks.md)

## 1. Context and evidence

The owner wants the primary assistant's avatar to resemble their face and to use supplied animations where they fit. The integration must also accept future animation packs without code paths named after these particular clips. “Nelson” is the owner's label; the inspected checkout uses `PetMark`, `PetSprite`, `MascotGigi`, `GigiAvatar`, and a separate world companion. The request does not establish that the supplied character is an approved likeness or that the clips are ready to distribute.

The four supplied examples were inspected locally as 480 × 480 H.264 MP4 files, 24 fps, five seconds each. Their white backgrounds are baked into the image; no alpha channel, rig, depth, or separate portrait master was supplied. The observations below describe potential uses, not required mappings:

| Example | Observed action | Candidate semantic use | Limitation |
|---|---|---|---|
| A | Standing figure with a luminous sphere | Presenting a result or an explicit reveal | Reads poorly as a small face icon; looping is visually repetitive. |
| B | Seated figure typing with headphones | Working or composing | Includes desk and computer; unsuitable for a compact circular crop. |
| C | Bust portrait blinking and looking sideways | Idle or listening accent | Closest of the four to a small portrait, subject to crop review. |
| D | Bust portrait lifting both arms | Optional greeting or success gesture | The first and last poses may need a deliberate transition. |

The videos remain in the local attachment drop. This SDD does not copy them into tracked source or claim that a generated face matches the owner. A representative frame, crop, compression, rights, and likeness require human review before publication.

### Existing surfaces

| Priority | Surface | Current path | Proposed treatment |
|---|---|---|---|
| P0 | Assistant's large portrait and home badge | `PetMark` in assistant intro, chat greeting, home badge, and assistant panel | Show the chosen appearance and appropriate motion state; retain name and controls. |
| P0 | Sidebar and chat activity marks | `PetMark` in assistant row, composer, timeline, work trace, and voice stage | Use a legible poster or short motion when large enough; keep current status text and dots. |
| P1 | First-run guide | `GuidePetFigure`, with `MascotGigi` fallback | Reuse the appearance only after onboarding layout and speech-bubble checks. |
| P1 | Society lead portrait and appearance preview | `AgentSwatch` / `GigiAvatar`; companion editor | Show the assistant identity's chosen appearance where the lead is the subject; do not replace other agents' portraits. |
| P2 | World companion | `petCompanions.ts`, `GigiCompanion.tsx`, 3D canvas | A separate 3D deliverable. A flat video is not a navigable, occludable, clickable world model. |

## 2. Goals

- Let the person select a face-based appearance for the primary assistant and see one coherent identity across eligible surfaces.
- Drive animation selection from semantic app state and a declarative motion pack; a new asset can replace an old one without changing state producers.
- Preserve existing active-pet choice, accessible status cues, and safe visual fallbacks.
- Support local review of a private likeness before an explicit distribution decision.

## 3. Non-goals

- Automatically reconstructing a 3D rig, transparent character, or lip synchronization from the supplied MP4 files.
- Face recognition, face verification, identity authentication, or generating more likeness assets.
- Replacing other agents, user profile photos, the product logo, or the person's selected pet without a deliberate appearance choice.
- Uploading private video to a remote service or committing source videos as part of this SDD.
- Changing task execution, voice capture, assistant personality, or the pet state vocabulary.

## 4. User stories

- **US-01 — Choose an appearance.** As the person, I can choose a portrait or motion pack for my primary assistant so its identity is consistent where the assistant appears.
- **US-02 — Understand activity.** As the person, I see a fitting animation for listening, working, speaking, and outcomes without losing text or status indicators.
- **US-03 — Reuse future media.** As a contributor, I can map a different supported asset to a semantic state through a validated manifest without editing each surface.
- **US-04 — Recover gracefully.** As the person, I see a stable portrait when media is absent, unsupported, slow, or failed, including when I request reduced motion.
- **US-05 — Control my likeness.** As the owner of private media, I can review the exact pack and its intended distribution before it is packaged or published.

## 5. Acceptance criteria

| ID | Story | Type | Observable result |
|---|---|---|---|
| AC-01 | US-01 | Happy | Selecting an approved appearance updates the primary assistant on the home portrait, assistant panel, sidebar, and eligible chat marks without changing names, navigation, or other agents. |
| AC-02 | US-02 | Happy | A listening signal shows the pack's listening motion when present; a work signal shows working; a speaking signal shows talking. The visible status label remains correct throughout. |
| AC-03 | US-02 | Domain invariant | A one-shot outcome finishes or reaches its declared safe cutoff, then returns to the latest ongoing state. A later state supersedes a stale animation. |
| AC-04 | US-03 | Cross-context | Substituting another valid pack with different file names, durations, and supported states changes the visual on all eligible surfaces without editing those surfaces or the state producers. |
| AC-05 | US-03 | Error | An invalid manifest, missing state asset, unsupported format, or decode failure produces a poster or existing default and never a broken media rectangle, a blank assistant, or a playback loop. |
| AC-06 | US-04 | Accessibility | With reduced motion requested, every surface shows its poster, announces state through existing text or accessible labels, and does not start video playback. |
| AC-07 | US-04 | Cross-context | On Windows, macOS, Linux, and a headless server, lack of a video or GPU decoder does not prevent app boot or opening the affected screen. |
| AC-08 | US-05 | Authorization | A private likeness pack stays local and out of source control and release artifacts until the owner approves the exact distributable assets and scope. A preview does not count as publication approval. |
| AC-09 | US-01 | Domain invariant | An explicitly selected pet continues to appear as selected unless the person changes the appearance choice; no migration silently overrides it. |
| AC-10 | US-04 | Error | If a personal pack is removed, older preference data resolves to a supported default without requiring the person to repair a file manually. |

## 6. Nonfunctional requirements

- **NFR-01 — Boot:** No media decoding, model loading, remote fetch, or transcoding is added to the boot-critical path. Media loads only when an eligible surface is visible.
- **NFR-02 — Bounded work:** Off-screen and reduced-motion renderers stop timers and playback; one-shot media has an explicit end or maximum duration in its manifest.
- **NFR-03 — Privacy:** Private likeness source files, derived frames, thumbnails, and metadata remain in app-owned local storage during preview. Logs, analytics, and diagnostics expose only asset IDs and sanitized failure reasons.
- **NFR-04 — Accessibility:** Status is never conveyed only by movement or color; the existing label, focus, and interaction of each surface remain usable.
- **NFR-05 — Portability:** The pack declares format and fallback stills, and the implementation checks format support per runtime. Unsupported media degrades locally.
- **NFR-06 — Fidelity:** Portrait crops, light and dark themes, and compact sizes receive visual review on the actual desktop app; an automated snapshot is insufficient for likeness approval.

## 7. Success measures and release gates

- Every P0 surface renders the selected identity and the same semantic state in an end-to-end desktop journey.
- A second synthetic pack with different media and a missing optional state passes the same journey, proving that the mapping is not clip-specific.
- Reduced motion, decode failure, missing file, and active-pet precedence pass automated checks and a manual desktop check.
- The owner separately accepts the exact likeness, crops, and intended distribution. Until then the feature may ship as a generic engine with a nonpersonal fixture, but the personal pack is not release-ready.

## 8. Assumptions and open decisions

- **Proposed default:** A newly configured personal appearance is opt-in and does not displace an explicitly selected pet. This preserves the existing selection contract. Product owner to confirm before implementation.
- **Proposed asset scope:** Build the generic state-to-media engine in the repository and keep this personal pack private until the owner reviews the final exported files and explicitly chooses whether they belong in a release. Product owner to decide at asset handoff.
- **World representation:** A 3D companion requires a separate compatible model and interaction review. A 2D overlay in the world would need its own design decision.
- **Asset rights:** The owner must confirm permission to redistribute any derived material, including visible logos and the character likeness, before publication.
