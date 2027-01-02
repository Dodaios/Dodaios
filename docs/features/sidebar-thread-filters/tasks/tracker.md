# Sidebar thread filters tracker

| Task | Status | Step | Evidence |
|---|---|---|---|
| T1 | in_review | review | Focused BL-007 + neighbor suites passed (46 files incl. i18n); `tsc -b` and production build passed; static gates run. First independent review found 4 behavior defects (folder reopen on New thread, team-only "Start a thread" CTA, popover reopening after Grid, keyboard focus loss) plus duplicate flag-name keys; all fixed with regression tests. Known limitation: the "Recently active (24h)" window only re-evaluates when sessions/teams/filters change. A second independent review of the fix head is still owed. |
