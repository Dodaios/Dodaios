# SAD: sidebar-thread-filters

Size: **S** · Route: **quick** · Backlog: **BL-007**

## 1. Architecture overview

All filtering runs purely client-side over data already in memory (`useThreadChatStore.sessions`,
`useThreadFlagsStore.flags`, `useTeamThreads().data`, and `useIdeThreadsStore.seen/archived/pinned`).
No backend route, WebSocket message, or database migration is added.

### Module boundaries

1. **`src/store/sidebarFilters.ts`** (Zustand store + persistence):
   - Holds `states: SidebarStateFilter[]` and `flags: SidebarFlagSelection` (`"none" | "any" | ThreadFlagKind[]`).
   - Persists to `localStorage` under `jarvis.sidebar.threadFilters.v1` with defensive JSON parsing
     and cross-window `storage` listener synchronization (matching `ideThreads.ts` and `threadFlags.ts`).
   - Exposes `toggleState`, `toggleAnyFlag`, `toggleFlagKind`, `removeState`, `removeFlagKind`,
     `clearFlagFilter`, and `clearAll`.

2. **`src/components/agentic/threads/sidebarFilterModel.ts`** (pure predicate & counting engine):
   - `matchesStateFilter(session, stateFilter, seen, openSessionId, nowMs)`:
     - `in_progress`: `activity === "running" || activity === "waiting"`
     - `waiting_on_you`: `asksPerson(rowState) || activity === "reply"`
     - `attention`: `asksPerson(rowState) || activity === "reply" || activity === "failed" || activity === "resumes" || rowState === "unseen"`
     - `recent`: `Math.max(session.updated_ms, threadOrderMs(session)) >= nowMs - RECENT_WINDOW_MS` (24 h, aligned with `chat_threads.py`'s `RECENT_S`)
   - `matchesTeamStateFilter(team, stateFilter, nowMs)`:
     - `in_progress`: `team.state === "running"`
     - `waiting_on_you` / `attention`: `team.state === "needs_input"`
     - `recent`: `team.updated_ms >= nowMs - RECENT_WINDOW_MS`
   - `matchesSidebarFilter(session, filter, flagsMap, seen, openSessionId, nowMs)`:
     - `(states.length === 0 || states.some(matchesState)) && (flags === "none" || matchesFlag)`.
   - `countSidebarFilters(sessions, teams, flagsMap, seen, openSessionId, nowMs)`:
     - Single O(N) pass computing counts for every state bucket, `anyFlag`, and each `ThreadFlagKind`.

3. **`src/components/agentic/threads/SidebarFilterControl.tsx`** (UI components):
   - `SidebarFilterButton`: mounted inside `SidebarHead` beside `sidebar-search` when `layout !== "grid"`.
     Opens the filter menu via `ThreadPopover`; the menu computes live counts from active,
     non-archived sessions and cached team rows.
   - `SidebarActiveFilterBar`: mounted at the top of `sidebar-chat-list` inside `ThreadTree` only when
     `hasActiveSidebarFilters(filter)` is true. Renders removable chips, match count, and Clear button.
   - `SidebarFilteredEmpty`: rendered when filters are active and zero threads/teams match.

4. **Thin wiring in existing files**:
   - `SidebarHead.tsx`: renders `<SidebarFilterButton />` beside `sidebar-search`.
   - `ThreadTree.tsx`: applies `matchesSidebarFilter` / `matchesTeamSidebarFilter` over `pinnedRows`,
     project threads, and team threads; auto-expands matching projects in render only (never mutating
     `jarvis.ide.threadExpansion.v2`); lifts `FOLD_STAGES` while filtered; hides empty projects.
     Keeps `ThreadTree.tsx` below the 1,000-line file-size gate.

## 2. Performance & responsiveness (ADR-0049)

- The menu observes the existing team query cache with fetching disabled, adding no request or
  polling interval.
- Filtering and counting use the already-loaded session and team arrays with linear work.
- No layout animations; press/hover transitions animate only `transform`, `opacity`, and colors
  within 150 ms with `prefers-reduced-motion` support.

## 3. Runner parity

- Uses only runner-agnostic fields from `AgentChatSession` (`threadActivity`, `threadRowState`,
  `updated_ms`, `last_message_ms`) and `useThreadFlagsStore`. Zero vendor/CLI branching.

## 4. Risks & mitigations

- **Risk:** Owner forgets a persisted filter is active after reload and thinks threads vanished.
  **Mitigation:** Active filter button carries a highlighted count badge, `SidebarActiveFilterBar`
  sits permanently at the top of the list with a one-click `Clear` button, and a zero-match state
  explicitly explains filters are hiding threads with a prominent `Clear filters` action.
- **Risk:** `ThreadTree.tsx` approaches the 1,000-line ratchet.
  **Mitigation:** All filter store, predicate, count, popover, active bar, and empty-state code
  lives in dedicated modules; `ThreadTree.tsx` contains only the list wiring.

## 5. ADR

No ADR required: strictly additive, local frontend state and UI, easily reversible.

## 6. Sequences

```mermaid
sequenceDiagram
  actor Owner
  participant Head as SidebarHead / SidebarFilterButton
  participant Store as useSidebarFiltersStore
  participant Tree as ThreadTree
  participant Model as sidebarFilterModel

  Owner->>Head: Click Filter icon
  Head->>Model: countSidebarFilters(activeSessions, teams, flags, seen)
  Head-->>Owner: Open ThreadPopover with live counts & custom flag names
  Owner->>Head: Toggle "Waiting on you" + Red flag
  Head->>Store: toggleState("waiting_on_you"), toggleFlagKind("red")
  Store->>Store: Persist to localStorage (jarvis.sidebar.threadFilters.v1)
  Store-->>Tree: Reactive Zustand update
  Tree->>Model: Filter pinnedRows, project threads & teamRows
  Tree-->>Owner: Render SidebarActiveFilterBar + auto-expanded matching projects
  Owner->>Tree: Click "Clear" (or chip ×)
  Tree->>Store: clearAll() / removeState()
  Store-->>Tree: Restore unfiltered list & saved folder expansion
```
