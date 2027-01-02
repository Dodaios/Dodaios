# Implementation slices — assistant-presence

> [Spec](./spec.md) · [Inventory](./inventory.md)

Each slice is one pull request, shippable on its own, in this order.

```mermaid
flowchart LR
  P1[P1 presence store<br/>+ resolvePresence] --> P2[P2 surfaces read it]
  P2 --> P3[P3 person signals<br/>typing, wake, attention]
  P2 --> P4[P4 outcomes in chat<br/>+ away queue]
  P1 --> P5[P5 gestures in<br/>motion format + dialog]
  P5 --> P6[P6 gesture triggers]
  P3 --> P7[P7 rest: away, night,<br/>idle variants]
  P6 --> P8[P8 expressiveness setting<br/>+ cooldowns]
  P7 --> P8
```

| Slice | Scope | Covers | Tests |
|---|---|---|---|
| P1 | `store/presence.ts` + pure `resolvePresence(signals, now)`; fold `petStateForVoice`, `livePetState`, `petForFamily`, scene map into one table. No surface change yet. | FR-01, FR-02, FR-04, AC-03 | Table test: signal fixture → `{base, gesture}`. |
| P2 | `PetMark reactive` and call sites #7, #9–#12, #16 read the store; keep literals only for previews. | FR-03, AC-01, AC-02 | Render every reactive surface per fixture; assert one row. |
| P3 | Composer typing, `WakeWordDetected`, `AgentAttentionChanged needs_input` as signals. | FR-05–FR-07, AC-04, AC-05 | Fake timers; typing during a running turn. |
| P4 | Outcome flash on chat surfaces; hidden-window queue → one `nod` on return. | FR-10, FR-11, AC-07 | `visibilitychange` fixture with 10 completions. |
| P5 | `gestures` and `idle_variants` in `jarvis-motion/1` (`motion.py`, store, routes, `PetMotion` plan), dialog "Gestures" group. | FR-08, FR-12, FR-13, AC-06, AC-08 | Manifest round-trip; old manifests load; dialog edit keeps gestures and clip labels. |
| P6 | Trigger mapping for `greet`, `nod`, `celebrate`, `concern`, `curious`, `perk`. | FR-09 | Event fixtures → gesture with fallback. |
| P7 | Away (window events), night window, idle variant scheduler (seeded). | FR-14, FR-15, AC-09, AC-10 | Fake clock over one hour; reduced motion. |
| P8 | `[ui] pet_expressiveness` via `config_writer`, Settings → My Pets control, cooldowns. | FR-16–FR-18, AC-11 | Config round-trip; calm hour plays nothing. |

Every slice: locale keys in all catalogs, `npm run build` checked in the Dev
app (`scripts/dev_preview.py`), done gate green.
