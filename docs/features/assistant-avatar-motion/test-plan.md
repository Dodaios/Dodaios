---
status: Draft
updated_at: "2026-12-10"
---

# Validation plan — assistant-avatar-motion

## Fixtures and evidence boundaries

- Use two synthetic packs: one still/video pack with every state, and one with different filenames, dimensions, durations, and missing optional states. Neither depicts a real person.
- Keep the four owner-supplied videos outside test fixtures and tracked files. They are visual references until export and distribution are approved.
- A unit test can prove resolution, cancellation, and fallback. It cannot prove likeness, crop quality, codec support in every WebView, or the owner's consent.

## Automated checks

| Gate | Cases | Evidence |
|---|---|---|
| Manifest validation | Required poster and idle, optional states, bounds, unsafe paths/URLs, unsupported kinds, malformed files | Focused parser tests. |
| Resolution | Every `PetState`, missing optional mapping, compact preference, active-pet precedence, reduced motion | Pure resolver tests using both packs. |
| Playback lifecycle | State change, one-shot end/cap, visibility loss, unmount, failed decode | Adapter tests with controlled media events. |
| Surface integration | Home, assistant panel, sidebar, composer/timeline, onboarding, Society lead only | Focused component tests and app journey. |
| Portability | No decoder, no GPU, headless backend, old preference, missing pack | Platform or compatibility checks. |
| Privacy | No personal attachments in Git, logs, screenshots committed as fixtures, or release bundle | Diff and artifact inspection. |

## Manual acceptance

1. Build the frontend bundle and inspect the actual desktop app. Check each P0 surface at compact and portrait sizes, in light and dark themes, while idle, listening, working, speaking, and after success/error.
2. Repeat with reduced motion, an unavailable media asset, and a selected pet. Confirm that status words, buttons, focus, and navigation still work.
3. Check playback and fallback on Windows, macOS, and Linux where supported; record any runtime that used its poster instead of video.
4. Review the exact final exported personal pack with the owner for likeness, visual quality, visible trademarks, and distribution. Record this human decision separately from technical test results.
5. Treat the world companion as a separate gate requiring a suitable 3D asset, navigation/occlusion review, and native interaction testing.

## Traceability

| Spec criterion | Primary evidence |
|---|---|
| AC-01, AC-02 | Surface integration and desktop journey. |
| AC-03, AC-04 | Resolver and playback tests with both synthetic packs. |
| AC-05, AC-10 | Invalid/missing pack and decode-failure tests. |
| AC-06, AC-07 | Reduced-motion and platform checks. |
| AC-08 | Artifact inspection plus explicit owner approval. |
| AC-09 | Active-pet precedence test and desktop check. |
