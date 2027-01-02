---
status: Implemented
updated_at: "2026-12-10"
---

# Implementation slices — assistant-avatar-motion

This is sequencing for a future implementation, not a claim that the feature or personal assets have been approved.

| Order | Deliverable | Completion evidence |
|---|---|---|
| T1 | Validate the versioned pack schema and implement a pure state-to-render-plan resolver using the existing `PetState` fallback chain. | Two unrelated synthetic packs and malformed-pack tests satisfy AC-03 to AC-05 and AC-10. |
| T2 | Add poster-first image/video adapters with cancellation, visibility, reduced-motion, decoder failure, and one-shot end handling. | Adapter tests and runtime checks satisfy AC-03, AC-05 to AC-07. |
| T3 | Wire the assistant visual boundary through `PetMark` and the lead portrait; preserve active-pet precedence and current labels. | P0 desktop journey and focused component tests satisfy AC-01, AC-02, and AC-09. |
| T4 | Extend the shared appearance choice to the onboarding guide and Society lead preview after size and layout review. | P1 desktop journey; no change to other agents. |
| T5 | Prepare a private candidate pack from owner media: poster, suitable crops, encoded variants, manifest, and source provenance. | Human review of likeness, motion fit, visible marks, and exact export; no media in Git. |
| T6 | Decide the distribution scope of the exact approved pack, then package only the assets covered by that decision. | Explicit owner approval plus artifact inspection for AC-08. |
| T7 | Scope a separate compatible world companion if desired. | New 3D design and native interaction evidence; no MP4-to-model assumption. |

Dependencies: T1 precedes T2 and T3; T2 and T3 precede T4. T5 may run privately in parallel with T1–T4. T6 requires T5 and the owner's exact-file decision. T7 is independent of the 2D renderer and must not block its generic engine.

## Implementation status (2026-12-11)

| Slice | State | Where |
|---|---|---|
| T1 | Done | `jarvis-motion/1` manifest (`dodaios/ui/pets/motion.py`), loader and store; pure resolver `src/lib/petMotion.ts`. Two unrelated synthetic packs in `petMotion.test.ts` and `tests/unit/ui/pets/test_motion.py`. |
| T2 | Done | `PetMotion.tsx`: poster first, video only when on screen and motion is allowed, remount on state change, one-shot end or `max_ms` cut-off hands over to idle, decode failure keeps the poster, poster failure shows the initial. |
| T3 | Done | `PetFigure.tsx` is the single visual boundary; `PetMark`, `AgentSwatch` (lead portrait), `CompanionMark`/`CompanionEditor`, the pets page and the onboarding guide draw through it. |
| T4 | Done | The onboarding guide and Society lead read the same active pet, so they follow without separate code. |
| T5 | Owner's step | "Create from video" in Settings → My Pets builds a private pack from any clips (framing per clip, state table, poster from the idle clip). The owner's own clips go through this flow on their machine; they are never committed. |
| T6 | Not needed | A motion pet is user content in the data directory. Built-in pets cannot use the format, so no likeness can ship in a release. |
| T7 | Open | The Verse's 3D companion keeps using a sprite sheet; a motion pet walks the Verse as Gigi. |

Decisions taken while implementing:

- **The appearance is a pet.** Instead of a separate appearance preference,
  a motion pack is a new pet format. Choosing it in My Pets is the explicit
  opt-in (D-04): nothing changes until the person selects it, no migration
  overrides an existing pick, and deleting it falls back to the default pet
  (AC-09, AC-10). It reuses `[ui] pet_id`, `PetChanged` and the existing
  fallback chain (D-02), so no new config field or event was added.
- **Private by construction (D-05).** Only `u…` ids may be motion pets; they
  live in `<data dir>/pets/`. Logs name only the pet id.
- **Clips are stored as sent.** The app has no video encoder; the store
  checks the container signature and size, and the route serves each clip
  only with its fixed media type and `nosniff`. Decodability is checked
  where it plays, with the poster as the fallback.

For every frontend slice, run relevant tests and static gates, rebuild `dodaios/ui/web/frontend/dist`, inspect the served bundle, and verify the visible behavior in the desktop Dev app. Technical tests and generated frames do not replace visual or likeness acceptance.
