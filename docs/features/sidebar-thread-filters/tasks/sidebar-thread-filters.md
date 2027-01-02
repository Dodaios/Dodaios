# T1: Sidebar thread filters

- **Covers:** AC-01, AC-02, AC-03, AC-04, AC-05, AC-06, AC-07, AC-08
- **Layer:** frontend (no backend/schema changes)
- **Status:** in_progress
- **Step:** gate

## Deliverables

1. `dodaios/ui/web/frontend/src/store/sidebarFilters.ts` — persisted Zustand store with safe
   `localStorage` handling and cross-window `storage` synchronization.
2. `dodaios/ui/web/frontend/src/components/agentic/threads/sidebarFilterModel.ts` — pure state,
   flag, team, combination, and count logic.
3. `dodaios/ui/web/frontend/src/components/agentic/threads/SidebarFilterControl.tsx` — header
   filter button + popover (`ThreadPopover`), active removable filter strip, and zero-match empty
   state.
4. Wire into `SidebarHead.tsx` and `ThreadTree.tsx` while keeping `ThreadTree.tsx` below the
   1,000-line file-size ratchet.
5. Add localized strings in all 5 locales (`en`, `pt`, `es`, `de`, `zh`).
6. Add unit and component tests (`sidebarFilters.test.ts`, `sidebarFilterModel.test.ts`,
   `ThreadTree.filters.test.tsx`, plus `SidebarHead.test.tsx` coverage) and capture isolated
   browser proof screenshots.
