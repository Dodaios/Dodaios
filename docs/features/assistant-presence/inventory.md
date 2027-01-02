# Inventory — where the assistant's pet animates today

> [Spec](./spec.md) · [Implementation slices](./tasks.md)

Snapshot of `origin/main` at `883715f73` (2026-12-11). Every place the active
pet (sprite or motion) is drawn, which state it plays, and where that state
comes from. File paths are under `dodaios/ui/web/frontend/src/` unless noted.

## 1. Rendering chain

```mermaid
flowchart LR
  subgraph producers[State producers]
    V[petStateForVoice<br/>PetMark.tsx]
    L[livePetState<br/>WorkTrace.tsx]
    F[petForFamily + useOutcomeFlash<br/>home/PanelStatus.tsx]
    S[PET_STATE per scene<br/>agentchat/botStage/scenes.ts]
    H[hard-coded literals]
  end
  V --> PM[PetMark]
  L --> PM
  F --> PM
  H --> PM
  S --> CTX[PetStageContext] --> CM[CompanionMark]
  PM --> PF[PetFigure]
  CM --> PF
  PF --> SP[PetSprite<br/>sheet rows]
  PF --> MO[PetMotion<br/>video clips]
```

- `PetFigure` picks `PetSprite` (jarvis-pet/1) or `PetMotion` (jarvis-motion/1).
- `PetMotion` shows the poster instead of a clip under reduced motion, below
  the pack's `min_motion_px` (default 32 px), off screen, or after a decode
  failure. One-shot states (`success`, `error`) play once, then idle.
- There is **no single owner** of "what the assistant is doing": five
  producers derive a state independently from different stores.

## 2. Call sites

| # | Surface | File:line | Size | State played | Source of the state |
|---|---|---|---|---|---|
| 1 | Home assistant panel header | `components/home/AssistantPanel.tsx:141` | 48 | thinking / searching / talking / working / listening / success / error / sleeping / idle | `usePanelNow` → `petForFamily`, `useOutcomeFlash`, voice on a call |
| 2 | Home pet badge | `components/home/AssistantPetBadge.tsx:49` | 48 | voice only | `reactive` → `petStateForVoice` |
| 3 | Chat greeting | `components/home/Greeting.tsx:50` | 48 | voice only | `reactive` |
| 4 | Sidebar assistant row | `components/layout/AssistantRow.tsx:69` | var. | voice only | `reactive` |
| 5 | Assistant intro page | `views/assistant/Intro.tsx:42` | 96 | voice only | `reactive` |
| 6 | Empty chats view | `views/ChatsView.tsx:502` | 96 | voice only | `reactive` |
| 7 | Voice stage (call) | `components/home/VoiceStage.tsx:164` | 48 | `talking` while speaking, else `working` | inline ternary (any other voice state, listening included, works) |
| 8 | Composer chip | `components/agentchat/AgentComposer.tsx:1125` | 20 | always `idle` | none (poster only: below 32 px) |
| 9 | Turn header, running | `components/agentchat/AgentTimeline.tsx:208` | 32 | always `working` | literal |
| 10 | Turn trace companion | `components/agentchat/AgentTimeline.tsx:544` | 32 | `talking` / `working` / `idle` | `livePetState` (last block is text?) |
| 11 | Work trace live node | `components/agentchat/WorkTrace.tsx:781` | 32 | `talking` / `working` | `livePetState` |
| 12 | Agentic IDE thread rows | `components/agentic/threads/ThreadTimeline.tsx:824,848,878` | 20–24 | always `working` | literal (poster only) |
| 13 | First conversation (onboarding) | `components/onboarding/conversation/FirstConversation.tsx:78` | 28 | always `idle` | none (poster only) |
| 14 | Guide pet (onboarding) | `components/onboarding/pet/GuidePet.tsx:95,120` | var. | `talking` while typing, then given state | local typing flag |
| 15 | Setup wizard done | `components/onboarding/setup/SetupWizard.tsx:84` | 34 | `success` | literal |
| 16 | Society swatch wearing a pet | `components/society/AgentSwatch.tsx:95` | var. | `working` / `idle` | agent `thinking` flag |
| 17 | Companion mark wearing a pet | `components/society/companion/CompanionMark.tsx:71` | var. | stage scene or `working` / `idle` | `PetStageContext` ← `PET_STATE[scene]` |
| 18 | Companion editor preview | `components/society/companion/CompanionEditor.tsx:35` | 44 | `success` when picked, else `idle` | selection |
| 19 | Pets gallery tiles / preview | `views/PetsView.tsx:185,258` | tile | `idle` / chosen preview state | settings UI |
| 20 | Verse 3D companion | `components/society/companion/GigiCompanion.tsx` | 3D | rig poses | needs a sprite sheet; a motion pet walks as Gigi |

Not a pet surface (checked): the desktop overlay orb (`ui/orb/overlay.py`,
pet look removed), Telegram and other channels (text only), OS notifications
(no avatar).

## 3. State coverage

| State | Who triggers it | Notes |
|---|---|---|
| `idle` | default everywhere | One clip, looped forever: no variation. |
| `listening` | voice `listening`; panel "waiting on you" | Never when the person types in the composer. |
| `thinking` | panel (activity family "thinking"); bot-stage scenes | Voice `thinking` plays `working` instead (#2–6, #7). |
| `talking` | voice `speaking`; streamed reply text | |
| `success` | panel outcome flash; setup wizard; companion editor | Chat surfaces #9–11 never celebrate. |
| `error` | panel outcome flash; voice `error` | |
| `sleeping` | app offline; voice `paused` | Never for "the person is away" or night time. |
| `working` | tool steps; literals #9, #12, #16 | The catch-all. |
| `searching` | panel (search/read/browse/recall); scenes | Chat surfaces play `working` for the same step. |
| `held` | **nobody** | Documented in `docs/pets.md` ("the pet is picked up"); no producer. |

## 4. Events the pet ignores today

Published on the bus (`dodaios/core/events.py`) or known only to the
frontend, with no pet reaction today:

| Event | Moment for a human-like reaction |
|---|---|
| `WakeWordDetected` | Perk up / turn towards the person before listening starts. |
| `AgentAttentionChanged` (`needs_input`, `done`) | Look up and wait; small nod when background work is done. |
| `MissionCompleted`, `JarvisAgentBackgroundCompleted` | Report back: success gesture the next time the person looks. |
| `ActionApprovalRequired` | Ask with a look (listening) on every surface, not just the panel. |
| `AchievementUnlocked` | Celebrate together. |
| `ErrorOccurred`, `ProviderHealthChanged`, `BudgetWarning` | Concerned look, outside a turn. |
| `IdleEntered` | Doze off when the person is away (no watcher publishes it yet). |
| `AnnouncementRequested` (reminders, spoken notices) | Get the person's attention. |
| Composer focus / typing (frontend only) | Attentive `listening` while the person writes. |
| Time of day, first open of the day, return after absence (frontend only) | Greeting; sleepy late at night. |

## 5. Findings

1. **Inconsistency.** The same moment plays different rows on different
   surfaces (voice thinking → `working` on the badge, `thinking` in the panel;
   a search step → `searching` in the panel, `working` in the trace).
2. **Dead vocabulary.** `held` has no producer; `searching` and `thinking`
   reach only the panel and the bot stage.
3. **No outcome in chat.** A finished turn celebrates only in the home panel.
4. **Small marks never move a motion pet.** #8, #12, #13 are under 32 px, so
   their hard-coded states are invisible for a motion pet (poster only).
5. **Monotony.** Idle is a single loop; a sprite has `accent_every`, a motion
   pet has nothing equivalent. Nothing varies with time, absence or context.
6. **One-way.** The pet never reacts to the person (typing, returning, wake
   word) — only to the assistant's own work.
