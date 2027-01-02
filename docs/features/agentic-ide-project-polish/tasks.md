# Implementation slices — agentic-ide-project-polish

> [Spec](./spec.md) · [Design](./sad.md)

Each slice is one pull request, shippable on its own, in this order.

```mermaid
flowchart LR
  S1[S1 staged project fold<br/>ThreadTree] --> S2[S2 active pet on<br/>project start]
  S1 --> S3[S3 Devin mode fold<br/>on read paths]
  S2 --> S4[S4 verify all in Dev app]
  S3 --> S4
```

| Slice | Scope | Covers | Tests |
|---|---|---|---|
| S1 | `ThreadTree.tsx`: replace `FOLDED_COUNT`/`showAll` with per-project stage index over `[3, 5, 15, ∞]`; show-more advances, show-less resets to 3; reuse `ide_threads.show_more`/`show_less` (+ any new key in every locale). | US-1, AC-01…06 | Component test: project with 20+ threads renders 3, each click reveals 5→15→all, show-less returns to 3; pinned/archived untouched. |
| S2 | Project start/home loading surface renders the active pet (`useActivePet` + `PetMark`/`PetFigure`/`PetMotion`, `reactive`) in place of the static default mark; pin the exact mount point against the running app first (candidates: `ThreadView` empty/draft state, IDE loading state). No hard-coded pet id; motion-safe fallback. | US-2, AC-01…05 | Render test with fake pets API (delayed → placeholder, sprite → idle row, motion → clip); reduced-motion fixture. |
| S3 | Fold `permission_mode` onto the provider ladder on read-side restores: `ThreadColumns.tsx:173`, `ContextHandoverDialog.tsx:93,144`, `agentChatDraft.ts` (`draftFromSession`), `store/agentChat.ts` `setDraft` patch path — foreign modes (e.g. `full-access`) → Devin default `ask`, Devin-native modes preserved. Backend `normalize_permission` unchanged. | US-3, AC-01…05 | Unit tests: catalog for `devin-cli`/`devin-cloud-cli` has no `full-access`; each restore path folds `full-access`→`ask`; existing `test_devin_modes.py` stays green. |
| S4 | `npm run build` in `dodaios/ui/web/frontend/`; verify all three in the running desktop app / Dev preview (`scripts/dev_preview.py`); `agent_done_gate.py` green. | all | Manual: long project folds in stages; project start shows active pet while loading; Devin picker shows only its five modes. |

Every slice: locale keys in all catalogs, frontend bundle rebuilt, done gate
green. S2 must not hard-code "nelson" — the owner's pet appears via the
active-pet selection (repo rule: works for every user).
