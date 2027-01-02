---
status: Draft
owner: "GVRO"
reviewers: ["Tech Lead"]
updated_at: "2026-12-29"
feature_size: "S"
---

# Spec: sidebar-thread-filters

> **Backlog:** BL-007 in [ideas.md](../../backlog/ideas.md).

## 1. Context

The unified sidebar lists every project's coding threads, pinned threads, and team threads on
every page of Dodaios. As active work accumulates across multiple projects and coding CLIs,
scanning the list to find running work, threads waiting for owner input, threads needing
attention, or flagged conversations becomes slow and noisy.

Every signal needed to classify threads already exists on the client:
- Thread lifecycle and ask states from `threadModel.ts` (`threadActivity`, `threadRowState`,
  `asksPerson`, `threadOrderMs`) driven by `AgentChatSession` fields already served by the
  backend (`running`, `waiting_on`, `needs`, `pending_questions`, `pending_approvals`,
  `resumes_ms`, `updated_ms`, `last_message_ms`).
- Team thread states from `TeamThreadRow` (`running`, `needs_input`, `done`, `updated_ms`).
- User-defined thread flags (`red`, `orange`, `blue`) and custom flag names in
  `useThreadFlagsStore`.

## 2. Goals

- Narrow the unified sidebar thread list quickly by high-value thread state and flag kind without
  leaving the current page or losing sight of active filters.
- Support four orthogonal, high-value state filters:
  1. **In progress** — actively working threads (`running`, `waiting`) and running team threads.
  2. **Waiting on you** — threads blocked on owner action (`question`, `approval`, `plan`,
     `access`, `reply`) and team threads in `needs_input`.
  3. **Needs attention** — anything waiting on you plus unseen replies (`unseen`), failed turns
     (`failed`), and quota-paused threads (`resumes`).
  4. **Recently active** — threads or team threads with activity within the last 24 hours
     (matching `RECENT_S = 24 * 3600` in `dodaios/agentic_ide/chat_threads.py`).
- Support flag filtering across the existing thread-flag kinds (`red`, `orange`, `blue`) as well
  as **Any flag**, always displaying the owner's custom flag names when set.
- Compose filters intuitively: OR within states, OR within flags, AND between states and flags.
- Show live counts per filter option, hide non-matching projects while filtered, auto-expand
  matching projects (without overwriting saved manual expansion), lift per-project fold limits
  while filtered, and offer one-click chip removal and "Clear filters".
- Keep the sidebar completely calm (zero extra vertical height) when no filter is active.

## 3. Non-goals

- Full-text search inside thread content (already handled by `ThreadSearch`).
- Server-side filter endpoints or SQLite schema changes.
- Filtering Grid terminal workspaces (`layout === "grid"`) or archived threads (archived threads
  remain inside each project's collapsed Archived section).
- Custom saved filter presets or boolean query syntax.

## 4. User stories

### US-01: Focus on active or blocked work

**As an** owner running multiple coding threads across projects
**I want** to filter the sidebar to threads that are in progress, waiting on me, needing
attention, or recently active
**So that** I can act on urgent threads immediately without scanning dozens of idle conversations

### US-02: Filter by thread flags

**As an** owner who marks important threads with colored flags (and custom names)
**I want** to filter the sidebar by any flag or specific flag kinds, alone or combined with a
status filter
**So that** I can return to flagged threads quickly using my own flag labels

### US-03: Never lose sight of hidden threads

**As an** owner with filters enabled
**I want** an always-visible active filter strip with removable chips, live match counts, and a
one-click clear action (plus a clear empty state when nothing matches)
**So that** I never mistake a narrowed view for missing threads

## 5. Acceptance criteria

- **AC-01:** In Chat mode (`layout !== "grid"`), `SidebarHead` shows a compact filter button next
  to Search. Clicking it opens an origin-aware popover listing the four state filters
  (`in_progress`, `waiting_on_you`, `attention`, `recent`) and flag filters (`any`, `red`,
  `orange`, `blue`) with live counts. In Grid mode (`layout === "grid"`), the button is hidden.
- **AC-02:** Selecting one or more state filters shows only matching threads (OR within states)
  across both Pinned and Projects, including matching team threads.
- **AC-03:** Selecting `Any flag` or one or more specific flag kinds (`red`, `orange`, `blue`)
  shows only threads carrying a matching flag (OR within flags), displaying custom flag names from
  `useThreadFlagsStore` live.
- **AC-04:** Combining state filter(s) and flag filter(s) intersects both groups (AND between
  states and flags).
- **AC-05:** While any filter is active:
  - projects with zero matching threads (and no matching team threads or active draft) are hidden;
  - projects with matches auto-expand without modifying saved `jarvis.ide.threadExpansion.v2`;
  - per-project fold limits (`Show more`) are lifted so all matching threads are visible;
  - an active filter strip at the top of the thread list shows removable pills, `matched / total`
    count, and a one-click `Clear` button;
  - if zero threads match, a calm empty state appears with a `Clear filters` button.
- **AC-06:** Active filters persist in `localStorage` (`jarvis.sidebar.threadFilters.v1`) with
  graceful degradation when storage is blocked or corrupted, and sync across windows via `storage`
  events.
- **AC-07:** Works identically across every coding-agent runner with zero vendor-specific
  branching.
- **AC-08:** All strings are localized across all 5 interface languages (`en`, `pt`, `es`, `de`,
  `zh`), keyboard-accessible (focus ring, `aria-expanded`, `aria-checked`, Escape closes popover
  and restores focus), and respect `prefers-reduced-motion`.

## 6. Test plan

| Test | Covers |
|---|---|
| `src/store/sidebarFilters.test.ts` | AC-02, AC-03, AC-04, AC-06 (storage fallback + cross-window sync) |
| `src/components/agentic/threads/sidebarFilterModel.test.ts` | AC-02, AC-03, AC-04, AC-07 (all states, flags, combinations, counts, 24h boundary, team threads, all runners) |
| `src/components/agentic/threads/ThreadTree.filters.test.tsx` | AC-01, AC-02, AC-03, AC-04, AC-05, AC-08 (popover interaction, active strip removal, auto-expand without mutating expansion storage, fold lifting, custom flag names, empty state, Grid hiding) |
| `src/components/layout/SidebarHead.test.tsx` | AC-01 (filter trigger beside Search, hidden in Grid mode, existing rows untouched) |
| Locale parity test + `tsc -b` + `npm run build` + `run_gates.py` | AC-08, file-size and static contracts |
| Isolated browser preview walkthrough (2-5 PNGs) | Visual verification across idle, popover open, active multi-filter strip, custom flag filter, and empty state |
