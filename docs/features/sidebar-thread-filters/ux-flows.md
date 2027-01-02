# UX Flows: sidebar-thread-filters

> **Backlog:** BL-007 · **Spec:** [spec.md](spec.md)

## Flow 1: Open filter menu from sidebar head

1. Owner sees the quiet filter icon button (`ListFilter`) immediately to the left of the Search
   icon in `SidebarHead`.
2. Clicking it opens a portalled `ThreadPopover` anchored below the button (auto-flipped if near
   the bottom edge, never clipped by the 264 px sidebar).
3. The menu displays:
   - **State** section: `In progress`, `Waiting on you`, `Needs attention`, `Recently active` —
     each with an icon, label, checkmark when selected, and right-aligned tabular count.
   - Separator.
   - **Flags** section: `Any flag`, then `Red`, `Orange`, `Blue` — each with its solid colored
     flag icon, custom user name (or localized default), checkmark when selected, and count.
4. Clicking an option toggles it immediately without closing the popover so multi-select takes
   one gesture per chip.
5. Pressing `Escape` or clicking outside closes the popover and returns focus to the filter button.

## Flow 2: Combine state + flag filters

1. Owner toggles `In progress` and `Waiting on you` → sidebar immediately narrows to threads
   matching either state (OR within states).
2. Owner also toggles the `Red` flag (`Important` or custom name) → sidebar narrows further to
   threads that are (In progress OR Waiting on you) AND flagged Red.
3. Selecting `Any flag` switches the flag selection to `"any"`; toggling a specific flag switches
   from `"any"` to that specific kind; toggling the last specific flag clears the flag filter.

## Flow 3: Scan and clear from the active filter bar

1. As soon as any filter is active:
   - The header filter icon shows a subtle primary tint and a compact count badge.
   - A compact **Active Filter Bar** appears directly at the top of `sidebar-chat-list` (above
     Pinned and Projects), showing one removable chip per active filter, a `shown / total`
     counter, and a `Clear` link.
2. Projects with zero matches disappear; projects with matches temporarily expand and lift their
   `Show more` fold limit so every match is visible at once.
3. Clicking `×` on any chip removes only that filter; clicking `Clear` resets all filters and
   restores the owner's saved folder expansion and fold stages intact.

## Flow 4: Zero-match recovery

1. When active filters match zero threads (e.g. `In progress` + `Blue` flag when no blue thread
   is running), both `Pinned` and empty project folders hide and a single calm empty-state block
   renders: `"No threads match these filters"` + a `Clear filters` button.
2. Clicking `Clear filters` restores the full list immediately.

## Flow 5: Live updates & Grid mode

1. While filtered on `In progress`, if a running thread finishes on a live poll/WS update, the
   list and filter counts re-evaluate automatically in place.
2. Switching to Grid layout (`layout === "grid"`) hides the filter button and leaves Grid
   workspaces unfiltered; returning to Chat layout resumes the active filter strip cleanly.
