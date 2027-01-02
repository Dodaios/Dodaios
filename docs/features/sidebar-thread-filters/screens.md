# Screens: sidebar-thread-filters

> **Backlog:** BL-007 · **Spec:** [spec.md](spec.md) · **Target width:** 264 px sidebar list column (and full-width mobile drawer)

## 1. Idle state (no active filters)

```
┌──────────────────────────────┐
│ Conversation ▾      [≡] [🔍] │  ← Filter icon (32×32) beside Search, muted-foreground
│ ✎ New chat                   │
│ ● Assistant                  │
├──────────────────────────────┤
│ PINNED / PROJECTS            │  ← Zero extra vertical space consumed
```

- Filter button: `h-8 w-8 rounded-lg text-muted-foreground hover:bg-secondary hover:text-foreground active:scale-[0.97]`.
- Hidden completely in Grid layout (`layout === "grid"`).

## 2. Filter popover open (portalled via `ThreadPopover`, width 252 px)

```
┌────────────────────────────┐
│ STATUS                     │
│  ◌ In progress         2   │
│  ⚠ Waiting on you  ✓   1   │
│  ● Needs attention     4   │
│  ◷ Recently active     7   │
├────────────────────────────┤
│ FLAGS                      │
│  ⚑ Any flag            3   │
│  ⚑ Important       ✓   2   │  ← red solid flag, custom name if renamed
│  ⚑ Follow up           1   │  ← orange solid flag
│  ⚑ Later               0   │  ← blue solid flag
├────────────────────────────┤
│  ✕ Clear filters           │  ← shown only when >= 1 filter active
└────────────────────────────┘
```

- Uses `ThreadPopover` (`bg-popover border-border rounded-xl shadow-float`), `ThreadMenuHeading`,
  `ThreadMenuItem`, `ThreadMenuSeparator` so light/dark themes and keyboard/Escape behavior match
  every other sidebar menu.
- Counts render in `text-xs tabular-nums text-muted-foreground` alongside a `Check` icon when active.

## 3. Active filter strip (top of `sidebar-chat-list`, 264 px column)

```
┌──────────────────────────────┐
│ Conversation ▾     [≡2] [🔍] │  ← active primary/secondary tint + compact count badge
│ ✎ New chat                   │
│ ● Assistant                  │
├──────────────────────────────┤
│ [Waiting on you ×] [⚑ Imp ×] │  ← wrapping chips (max-w-full truncate)
│ 1 of 12 shown         Clear  │  ← quiet tabular count + one-click Clear
├──────────────────────────────┤
│ PROJECTS                [+]  │
│ ▾ App                        │  ← auto-expanded, non-matching projects hidden
│   ◆ Fix login     ⚑ Needs…   │
```

- Chips use `bg-secondary text-foreground rounded-full px-2 py-0.5 text-xs` with `×` remove
  button (`active:scale-95`). Flag chips carry their colored `Flag` icon.

## 4. Zero-match empty state

```
┌──────────────────────────────┐
│ [In progress ×] [⚑ Later ×]  │
│ 0 of 12 shown         Clear  │
├──────────────────────────────┤
│  No threads match these      │
│  filters.                    │
│  [Clear filters]             │
└──────────────────────────────┘
```

- Centered quiet card (`rounded-lg border border-border/70 bg-muted/40 px-3 py-4 text-center`),
  keeping the sidebar calm and offering an immediate one-click reset.

## 5. Accessibility & motion

- Filter trigger: `aria-haspopup="dialog"`, `aria-expanded`, descriptive `aria-label` reflecting
  active filter count.
- Menu options: `role="menuitemcheckbox"`, `aria-checked`, full keyboard navigation, `Escape`
  closes and restores focus to trigger.
- Active chips: each remove button has `aria-label="Remove filter: <label>"`.
- Micro-interactions: `duration-150 ease-out` transitions on `transform`, `color`, `background-color`
  only; no keyboard-triggered animation; respects `prefers-reduced-motion`.
