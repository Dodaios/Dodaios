# SAD — agentic-ide-project-polish

## Building blocks

| Block | Change | Where |
|---|---|---|
| Project thread fold | Replace the `showAll` boolean + `FOLDED_COUNT = 20` with a per-project stage index over `[3, 5, 15, ∞]`; the existing show-more/show-less row advances/resets the stage | `frontend/src/components/agentic/threads/ThreadTree.tsx` (`projectRow`, `shown`, toggle ~L579/L702) |
| Project start pet | Render the active pet (`PetMark`/`PetFigure`/`PetMotion`, `useActivePet()`, `reactive`) in place of the static default mark on the project start loading surface | Agentic IDE project start/draft surface (pinned at implementation; `ThreadView` empty state / IDE loading state candidates) |
| Devin mode fold | Fold `permission_mode` through the provider ladder on every read-side restore path (draft columns, context handover, `draftFromSession`, `setDraft` patch) so only `_DEVIN` modes display or submit | `frontend/src/components/agentic/threads/ThreadColumns.tsx`, `ContextHandoverDialog.tsx`, `store/agentChat.ts`, `agentChatDraft.ts`; backend guard unchanged in `agent_chat/permissions.py` |

## US-1 — staged fold

```mermaid
flowchart LR
  A[project open] --> B[stage 0: 3 threads]
  B -->|show more| C[stage 1: 5 threads]
  C -->|show more| D[stage 2: 15 threads]
  D -->|show more| E[stage 3: all]
  E -->|show less| B
  B -. hidden count in label .-> B
```

`shown = inFolder.slice(0, LIMITS[stage])` where `LIMITS = [3, 5, 15, Infinity]`.
Stage lives in a `Record<projectId, number>` beside today's `showAll` map;
the day-break and drag logic consume `shown` unchanged.

## US-2 — pet on project start

```mermaid
flowchart TD
  S[project start screen loading] --> P{useActivePet answered?}
  P -->|no| PH[existing placeholder box]
  P -->|yes| M{pet kind}
  M -->|sprite| F[PetFigure idle row + look-around]
  M -->|motion| V[PetMotion idle/happy clips]
  F --> R[reactive presence while loading]
  V --> R
```

No new pet asset and no hard-coded id: the owner's NELSON is simply the
active pet. Reduced motion falls back to the pet's static frame via the
components' existing behaviour.

## US-3 — Devin mode fold

```mermaid
flowchart LR
  subgraph read paths
    A[stored session.permission_mode] --> F
    B[draft row / handover patch] --> F
    C[setDraft permissionMode patch] --> F
  end
  F{provider is devin?} -->|yes| N[normalize_permission devin-cli<br/>foreign mode -> ask]
  F -->|no| L[onLadder fold as today]
  N --> D[draft.permissionMode]
  L --> D
  D --> P[AccessPicker shows only _DEVIN ids]
  D -->|session create| API[backend normalize_permission guard]
```

The backend fold already exists (`permissions.py` Devin branch); this change
applies the same rule on the frontend read paths so a stale `full-access`
never reaches the picker label or the request body.
