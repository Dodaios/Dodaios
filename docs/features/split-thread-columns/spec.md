---
status: Draft
owner: "GVRO"
reviewers: ["Tech Lead"]
updated_at: "2026-12-27"
feature_size: "S"
---

# Spec: split-thread-columns

> **Backlog:** BL-005 in [ideas.md](../../backlog/ideas.md).

## 1. Context

Threads open side by side in up to four columns, a number fixed in the code. On an
ultrawide screen there is room to follow more.

## 2. Goals

- The person chooses how many threads may sit side by side, from 2 to 8. The default stays 4.
- Every place that opens a column follows that one limit.

## 3. Non-goals

- Column widths, saved layouts, or splitting whole app sections.
- Syncing the limit between computers: it follows the screen, so it is kept per computer.

## 4. User story

### US-01: Follow more threads on a wide screen

**As a** person with a wide screen
**I want** to set how many threads can be open side by side
**So that** I can use the whole screen

## 5. Acceptance criteria

- **AC-01:** Settings, in the app group, offers 2 to 8 and marks the current limit. A pick applies
  at once, without a restart, also in the app's other windows.
- **AC-02:** Dropping a thread, "Open side by side" and the further models of a new thread stop at the limit.
  At the limit, a dropped thread replaces the column it is dropped on.
- **AC-03:** Lowering the limit closes nothing, also after a reload. It only stops new columns
  until there are fewer than the limit; open ones can still be moved.
- **AC-04:** The limit survives a reload. Without a stored limit, or with one that is not offered, it is 4.
- **AC-05:** The setting is translated in every interface language and found by the settings search.

## 6. Test plan

| Test | Covers |
|---|---|
| `src/store/ideThreads.test.ts` | AC-01 (other windows), AC-03, AC-04 |
| `src/views/settings/ThreadColumnsRow.test.tsx` | AC-01 |
| `src/components/agentic/threads/ThreadColumns.test.tsx`, `AlsoModels.test.tsx` | AC-02 |
| locale parity and `settingsSearch.test.ts` | AC-05 |
