# SAD: split-thread-columns

Size: **S** · Route: **quick** · Backlog: **BL-005**

## Design

- `store/ideThreads.ts` holds `maxColumns` beside the columns it limits. It replaces the constant
  `MAX_THREAD_COLUMNS`; the drop target, the thread menu and the further models read it from there.
- It is stored in the window's own storage, like the app zoom and the open columns: it depends on the
  screen, and the backend never needs it. A `storage` event carries it to other windows.
- Restoring columns is bounded by the largest limit offered, not by the person's, so a lower limit
  never drops an open thread on reload.
- `views/settings/ThreadColumnsRow.tsx` is one row in the existing app settings card.

## Risks

- Each side column has its own live chat connection, so 8 columns cost more than 4. That is the
  person's choice, the default is unchanged, and 8 is the ceiling.
- A column is at least 300 px wide; on a narrow window the row of columns scrolls sideways, as before.

No ADR: the change is local to the frontend and easy to reverse.
