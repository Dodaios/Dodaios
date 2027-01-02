---
status: Draft
owner: "Tech Lead"
reviewers: ["Product owner", "Design", "Privacy"]
updated_at: "2026-12-10"
feature_size: "M"
target_surfaces: [web-frontend, desktop-app]
---

# Software Architecture Document — assistant-avatar-motion

## 1. Introduction and goals

**Intent.** Give the primary assistant a format-independent visual identity: semantic activity selects a motion, a validated pack supplies media, and each surface renders the best available representation. The first candidate pack may depict the owner, but the design must work with unrelated characters and formats.

**Quality priorities:** consistent identity across surfaces; graceful presentation when media fails or motion is disabled; private-by-default handling of a likeness. The product owner approves appearance and distribution, Design approves crops and transitions, and the Tech Lead approves the integration contract.

## 2. Constraints

- The existing `PetState` vocabulary and fallback chain in `src/lib/petStates.ts` are shared with the Python pet contract. The avatar feature consumes them; it does not redefine or reorder them.
- `PetMark` already reaches most assistant surfaces. `PanelStatus` derives the panel's activity, `petStateForVoice` maps voice state, and `PetSprite` owns existing sprite playback.
- The lead's `GigiAvatar`, onboarding's `MascotGigi`, and the world `GigiCompanion` are separate renderers. The world renderer owns navigation, focus, and GPU resources; MP4 cannot replace that model directly.
- Frontend changes require a built bundle and verification in the running desktop app. All supported locales, operating systems, reduced-motion settings, and a headless server must continue to work.
- No personal media is added to tracked files by this design document. No media work moves to the boot path.

## 3. Context and scope

The person selects an assistant appearance. App state produces a semantic motion state. The presentation layer resolves an asset and renders it in the available space. Media is inert presentation data; it never grants permission, starts a tool, or changes voice behavior.

```mermaid
flowchart LR
    Person[Person] --> Choice[Appearance choice]
    App[Voice and activity state] --> Resolver[Motion resolver]
    Choice --> Resolver
    Pack[Validated local motion pack] --> Resolver
    Resolver --> UI[Assistant surfaces]
    UI --> Person
```

The trust boundary is pack ingestion. A file or manifest from outside the application is untrusted until its type, size, paths, state names, and referenced media are validated. The first implementation can use packaged assets; a later local-import flow must use the same validation and app-owned storage.

## 4. Solution strategy

1. Keep **assistant identity**, **appearance selection**, and **active pet** separate. A selected appearance has an explicit precedence rule; changing the default does not silently override an active pet.
2. Define a versioned `MotionPack` descriptor. It maps semantic states to entries with an asset ID, renderer kind, poster, loop or one-shot policy, duration cap, crop/focal data, and supported presentation sizes. The manifest is data, not code.
3. Resolve `(appearance, semantic state, surface capability, reduced motion)` to a render plan. Resolve an absent optional state through the existing fallback chain; if its media fails, use the poster and then the existing default. The plan carries a reason code for diagnostics.
4. Render behind one assistant visual boundary used by `PetMark` and the lead portrait. Start with still-image and video adapters plus the existing sprite adapter. A model adapter is a separate extension and must respect its host's lifecycle.
5. Keep the media pack lazy. Preload only the visible surface's poster. Defer video loading until the surface is visible and motion is permitted; pause and release it when hidden.
6. Keep small marks legible. The same semantic state may resolve to a still portrait at 20–32 px, a cropped short motion at 48–96 px, and a full-frame scene only in a spacious portrait stage. The manifest declares suitability; it does not force every clip into every box.

### State and media contract (proposed)

```json
{
  "schemaVersion": 1,
  "id": "example-portrait-pack",
  "poster": "portrait-still",
  "assets": {
    "portrait-still": { "kind": "image", "path": "portrait.webp" },
    "idle-motion": { "kind": "video", "path": "idle.webm", "poster": "portrait-still", "loop": true, "maxDurationMs": 5000 }
  },
  "states": { "idle": "idle-motion", "listening": "portrait-still" },
  "surfaces": {
    "compact": { "preferStill": true, "focalPoint": [0.5, 0.35] },
    "portrait": { "preferStill": false, "focalPoint": [0.5, 0.4] }
  }
}
```

The schema is illustrative. Do not adopt file extensions or durations from this example as universal requirements. A pack must provide an `idle` representation and a stable poster; optional states may be omitted. Pack IDs are opaque and do not encode a person's name.

## 5. Building-block view

```mermaid
flowchart TB
    subgraph Producers[Existing state producers]
      Voice[Voice state]
      Activity[Panel and turn activity]
      PetStates[PetState vocabulary]
    end
    subgraph Frontend[Web frontend in desktop app]
      Choice[Appearance preference]
      Registry[Validated pack registry]
      Resolver[Pure render-plan resolver]
      Visual[Assistant visual boundary]
      Adapters[Image / sprite / video adapters]
    end
    Voice --> Resolver
    Activity --> Resolver
    PetStates --> Resolver
    Choice --> Resolver
    Registry --> Resolver
    Resolver --> Visual --> Adapters
    Adapters --> Marks[Home / sidebar / chat / guide / lead portrait]
```

**Integration seams.** `PetMark` is the broadest seam for the person's assistant. `AgentSwatch` must distinguish lead identity from other agents. `GuidePetFigure` and its fallback must read the same choice. The world companion is outside the first renderer set and remains on its existing model path. The specific persistence location for appearance choice is an implementation decision; it must have a reader and migration behavior before a field is added.

## 6. Runtime flow

```mermaid
sequenceDiagram
    participant S as Existing activity source
    participant R as Render-plan resolver
    participant M as Media adapter
    participant V as Visible surface
    S->>R: semantic state + identity choice
    R->>R: pack entry or fallback chain
    R-->>V: poster immediately
    alt visible and motion allowed and format supported
      V->>M: load selected media
      M-->>V: frames or decoded playback
    else absent, reduced motion, or failed decode
      V->>V: retain poster and status label
    end
    S->>R: newer semantic state
    R->>M: cancel stale media
    R-->>V: latest render plan
```

One-shot entries finish or hit `maxDurationMs`, then return to the latest ongoing state. A state change cancels a stale load or playback. A loop is permitted only for states and assets explicitly marked to loop. No renderer should infer looping solely from MP4 duration.

## 7. Deployment and data

The generic registry, resolver, adapters, and synthetic fixture live in the frontend package. Distributable packs are built with the frontend bundle only after their exact files have been reviewed. Private candidate packs remain outside the repository and release bundle until an explicit owner decision. A future local-import feature may persist validated packs in app-owned user storage; this SDD does not add a raw configuration write or a new API field.

The original MP4 files are source material, not the production package. Export work must produce an approved poster, compact crop, encoded variants for supported runtimes, metadata policy, and a manifest. White backgrounds must be consciously accepted or removed in an authoring workflow; CSS blending is not a transparency substitute.

## 8. Cross-cutting concerns

- **Privacy:** Do not log paths, thumbnails, face features, or media bytes. No remote upload or analytics of likeness. Any eventual import, export, or delete flow must be explicit and reversible.
- **Accessibility:** Honor reduced motion before loading animation; retain text labels and focus semantics. Decorative media stays hidden from assistive technology when the parent already names the assistant.
- **Security:** Validate manifest schema and asset references; reject path traversal, remote URLs by default, unsupported media, oversized files, and unsafe markup. Do not render untrusted SVG or execute manifest content.
- **Reliability:** Poster-first rendering, format detection, timeout/cancellation, per-surface error fallback, and no boot-path dependency.
- **Internationalization:** State labels and errors use the shared language resolver and locale catalogs; media IDs are never shown as user-facing text.

## 9. Architecture decisions and alternatives

| Decision | Proposed choice | Alternative and reason deferred |
|---|---|---|
| D-01 | Semantic state to manifest entry, independent of filenames | One component per supplied clip duplicates behavior and cannot accept future packs. |
| D-02 | Reuse current `PetState` as the activity input | A new vocabulary would drift from existing voice, panel, Python, and sprite behavior. |
| D-03 | Poster-first 2D rendering for portrait surfaces | A 3D remake is separate work and cannot be inferred from four flat videos. |
| D-04 | Keep active-pet precedence until the person opts in | Silent replacement would break an existing personal choice. |
| D-05 | Keep personal assets private pending exact approval | A committed likeness is distributed to every repository consumer. |

These are design proposals, not owner-approved ADRs. D-04 and D-05 require explicit product-owner decisions before implementation or packaging.

## 10. Quality scenarios

| Scenario | Expected behavior | Verification |
|---|---|---|
| The app boots with a missing personal pack | Boot succeeds; the first eligible surface uses the default | Headless and desktop smoke checks (NFR-01, NFR-05). |
| A 5-second one-shot is interrupted by speech | Old media stops; speaking state becomes visible and named | Fake event sequence and desktop check (NFR-02, NFR-04). |
| The person enables reduced motion | No video starts, including on newly mounted surfaces | Browser and desktop reduced-motion check (NFR-02, NFR-04). |
| A compact mark receives a full-body scene | Legible poster is used, without an illegible crop | 20, 24, 32, 48, and 96 px visual matrix (NFR-06). |
| A media decoder rejects a video | Poster remains and status text stays accurate | Injected decode failure in all target runtimes (NFR-05). |
| A candidate pack contains private media | No source video or derived thumbnail enters the tracked tree or release | Git diff and artifact inspection (NFR-03). |

## 11. Risks and unresolved decisions

| Risk or decision | Severity | Owner | Resolution gate |
|---|---|---|---|
| The generated portrait may not faithfully represent the owner | High | Product owner | Human likeness and crop approval on the desktop app. |
| The personal pack may be unsuitable for redistribution | High | Product owner | Explicit review of exact exported files, visible marks, and distribution scope. |
| Active-pet versus personal-appearance precedence may be misunderstood | Medium | Product owner | Confirm opt-in behavior before changing preferences. |
| Codec support and decoded memory vary by runtime | Medium | Tech Lead | Platform matrix with poster fallback. |
| A full-body scene may look cramped in compact UI | Medium | Design | Size-by-size portrait review. |
| The world companion needs 3D geometry and movement | Medium | Design / Tech Lead | Separate scoped design and native interaction check. |

## 12. Glossary and references

The [feature glossary](./CONTEXT.md) defines identity, appearance, motion pack, and surface. The [spec](./spec.md) owns user-facing outcomes; the [test plan](./test-plan.md) owns evidence. Current-code reference points are `src/components/pets/PetMark.tsx`, `src/lib/petStates.ts`, `src/components/home/PanelStatus.tsx`, `src/components/society/AgentSwatch.tsx`, and `src/components/society/companion/GigiCompanion.tsx`, all relative to `dodaios/ui/web/frontend/`.
