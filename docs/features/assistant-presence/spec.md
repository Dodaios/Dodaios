---
status: Draft
owner: "Product owner"
reviewers: ["Design", "Tech Lead", "Accessibility"]
updated_at: "2026-12-11"
feature_size: "L"
---

# Spec — assistant-presence

> [Inventory](./inventory.md) · [Implementation slices](./tasks.md) ·
> Builds on [assistant-avatar-motion](../assistant-avatar-motion/spec.md)

## 1. Context and evidence

The assistant now wears a pet, including a motion pet made from the person's
own clips (`jarvis-motion/1`). The [inventory](./inventory.md) shows that the
pet reacts only to the assistant's own work, through five independent state
producers that disagree with each other, leave `held` unused, never celebrate
in chat, and never react to the person. Idle is one loop forever.

The owner's goal: make the assistant feel more human and closer to the
person, so its face carries presence — attention, acknowledgement, emotion,
rest — not only a progress indicator. The pet must stay calm enough to live
in a work tool all day.

## 2. Goals

- **G1 — One voice of truth.** A single presence model decides what the
  assistant is doing and feeling; every surface asks it instead of deriving
  its own row. The same moment shows the same row everywhere.
- **G2 — Reacts to the person.** The pet notices the person: it turns
  attentive when they type or say the wake word, greets them when they come
  back, and looks up when something needs them.
- **G3 — Expressive moments.** Short gestures (greet, nod, celebrate,
  concern, curious) on meaningful events, as optional data a pet may
  provide; a pet without them borrows an existing row.
- **G4 — Alive at rest.** Idle varies (accents, variants, time of day,
  dozing when the person is away) without ever demanding attention.
- **G5 — Calm by default.** Cooldowns, priorities and a person-facing
  "expressiveness" setting keep it from becoming noise; reduced motion and
  small marks stay respected.

## 3. Non-goals

- Lip-sync, face tracking, camera or microphone analysis of the person.
- Generating new likeness media, or any network call to animate.
- Inferring the person's emotions from their messages.
- A new personality or new spoken lines (voice text is out of scope; only
  what the face does).
- Replacing the Verse 3D companion's rig (it keeps its own poses; it may
  read the same presence model later).

## 4. User stories

- **US-01 — Consistent face.** As the person, I see the same expression for
  the same moment in the panel, the sidebar, the chat and on a call.
- **US-02 — It notices me.** When I start typing or say the wake word, the
  assistant visibly turns its attention to me.
- **US-03 — It waits for me.** When something needs my decision, every
  visible face looks at me (listening), not only the home panel.
- **US-04 — It shares outcomes.** When a turn, a mission or background work
  finishes, the face reacts once (success or concern), in chat too; work that
  finished while I was away is acknowledged once when I come back.
- **US-05 — It greets me.** The first time I open the app in a day, or after
  a long absence, it greets me once.
- **US-06 — It rests.** When I have been away for a while, or late at night,
  it dozes; it wakes when I return.
- **US-07 — I choose how lively.** I can set expressiveness to *calm*,
  *normal* or *lively*, and *calm* plays no spontaneous gestures.
- **US-08 — My clips, my gestures.** When I create or edit a motion pet I
  can assign clips to the new gestures and several idle variants.

## 5. Requirements and acceptance criteria

### 5.1 Presence model (G1)

- **FR-01** A frontend store `presence` exposes `{ base: PetState, gesture:
  Gesture | null, since }`. `base` is the lasting state; `gesture` a one-shot
  that plays over it and hands back.
- **FR-02** Producers publish *signals*, not rows: voice state, turn
  activity family, turn outcome, attention transitions, composer focus /
  typing, wake word, app visibility, person idle/active, time of day, bus
  events. Mapping signals to rows lives in one pure function
  `resolvePresence(signals, now) → {base, gesture}`.
- **FR-03** `PetMark` with `reactive` (and the literal-state call sites
  #7, #9, #10, #11, #16 of the inventory) read the presence store. Literal
  states remain allowed only for previews (`PetsView`, companion editor,
  setup wizard).
- **FR-04** Priority, highest first: on a call (voice) › needs the person
  (approval / question) › person typing › running turn (activity family) ›
  pending outcome › rest (asleep / idle).
- **AC-01** Given a turn whose current step is a search, the panel, the
  trace node and the sidebar mark all play `searching` (today: `searching`
  vs `working`).
- **AC-02** Given the voice is `thinking`, every reactive mark plays
  `thinking`, and the voice stage too.
- **AC-03** `petStateForVoice`, `livePetState`, `petForFamily` and the
  scene map are either removed or become private helpers of
  `resolvePresence`; a test pins one table of signal → row.

### 5.2 Reacting to the person (G2, US-02, US-03)

- **FR-05** Composer focus with text being typed sets `base = listening`
  while no turn is running; it ends 1.5 s after the last keystroke.
- **FR-06** `WakeWordDetected` plays gesture `perk` (falls back to
  `listening`) before voice `listening` begins.
- **FR-07** An `AgentAttentionChanged` with `transition = needs_input` for
  the assistant sets `base = listening` on every reactive mark until the
  card is resolved.
- **AC-04** Typing in the composer of an idle chat switches the sidebar mark
  to `listening` within 200 ms and back to `idle` ≤ 2 s after typing stops.
- **AC-05** Typing never interrupts a running turn's state.

### 5.3 Gestures (G3, US-04, US-05, US-08)

- **FR-08** New optional one-shot gestures: `greet`, `nod`, `celebrate`,
  `concern`, `curious`, `perk`. They are **not** sprite rows of the fixed
  vocabulary; they extend the motion format and, optionally, a sprite
  manifest's extra rows. Each has a fallback: `greet → success`, `celebrate
  → success`, `nod → success`, `concern → error`, `curious → thinking`,
  `perk → listening`.
- **FR-09** Triggers: `greet` on the first visible open of the day or after
  ≥ 2 h away; `nod` on `needs_input` resolved and on background work done;
  `celebrate` on `AchievementUnlocked` and `MissionCompleted`; `concern` on a
  turn error, `ErrorOccurred` or a provider going unhealthy; `curious` when
  a turn starts with a question from the person (ends with "?") — a
  surface-level cue, never content analysis.
- **FR-10** Outcome in chat: a turn that ends while visible plays `success`
  or `concern` once on the chat surfaces too (today only the panel).
- **FR-11** Work finished while the window was hidden queues one `nod` (not
  one per item) played on the next `visibilitychange` to visible.
- **FR-12** Motion manifest gains `"gestures": {name: {file, max_ms?,
  focal?, zoom?}}` (same rules as a one-shot motion) and the create / edit
  dialog shows them in a collapsed "Gestures" group with "Borrow" default.
- **AC-06** A pet without `celebrate` plays its `success` clip on
  `AchievementUnlocked`.
- **AC-07** Ten missions finishing while the window is hidden produce one
  `nod` on return.
- **AC-08** A motion pet's existing manifests load unchanged
  (`gestures` optional); the parity test for `PET_STATES` is unchanged.

### 5.4 Alive at rest (G4, US-06)

- **FR-13** Idle variants: a motion pet may map `idle` to a list of clips
  (`"idle_variants": [file…]`); presence plays the main idle loop and, every
  25–60 s (random, seeded per session), one variant once.
- **FR-14** Person away: no pointer/keyboard input in the app window and the
  window hidden or unfocused for ≥ 10 min → `base = sleeping`; any input or
  visibility returns `idle` with `greet` if ≥ 2 h passed. Frontend-only
  (window events); no OS-wide input watcher.
- **FR-15** Night: between 23:00 and 06:00 local time with no running turn,
  idle variants pause and the idle loop may be replaced by `sleeping` after
  5 min without input.
- **AC-09** With reduced motion requested, no variant, gesture or state
  change starts a video; the poster stays (existing `PetMotion` rule).
- **AC-10** Over a 1-hour idle session at *normal*, at most 1 gesture or
  variant starts per 25 s on any single mark.

### 5.5 Calm by default (G5, US-07)

- **FR-16** Setting `[ui] pet_expressiveness = "calm" | "normal" | "lively"`
  (default `normal`), written through `config_writer`, shown in Settings → My
  Pets. *calm*: no idle variants, no `greet`/`curious`/`perk`; outcomes only.
  *lively*: variant interval 12–30 s.
- **FR-17** Per-gesture cooldown (default 60 s; `greet` once per 2 h) and a
  global minimum of 4 s between gestures.
- **FR-18** Only marks ≥ `min_motion_px` and on screen play gestures
  (existing `PetMotion` rules); a gesture is never queued for an off-screen
  mark.
- **AC-11** At *calm*, a one-hour session with no turn plays no gesture.

## 6. Non-functional requirements

- **NFR-01 Performance.** The presence store updates at most 10 times per
  second; no new timers when no mark is mounted; nothing added to the boot
  critical path; at most one `<video>` per visible mark as today.
- **NFR-02 Platform parity.** Pure frontend logic plus existing bus events:
  Windows, macOS, Linux and the headless server (no screen → no marks, no
  cost).
- **NFR-03 Runner-agnostic.** Turn signals come from the shared timeline
  model, never from a single coding-agent runner; agentic IDE thread rows
  read the same store.
- **NFR-04 Privacy.** No signal leaves the machine; no content analysis
  beyond the trailing "?" of the person's own message; logs name gestures,
  never message text.
- **NFR-05 Accessibility.** Gestures are decorative (`aria-hidden`); status
  text stays the source of truth; reduced motion respected (AC-09).
- **NFR-06 Locales.** New setting and dialog labels in every locale catalog.

## 7. Success measures

- Zero disagreements in a test that renders every reactive surface for each
  signal fixture (AC-01, AC-02).
- Owner review: in a day of normal use the pet is described as "present"
  and not "distracting" at *normal*.
- No measurable frame-time regression in the chat timeline with 200 turns.

## 8. Open questions

| # | Question | Owner | Default if unanswered |
|---|---|---|---|
| Q1 | Should sprite pets get gesture rows too (manifest `extra_rows`), or gestures stay motion-only at first? | Design | Motion-only in v1; sprites borrow fallbacks. |
| Q2 | Is the night window (FR-15) fixed or tied to quiet hours if the app has them? | Product | Fixed 23:00–06:00, local time. |
| Q3 | Should the desktop overlay orb show the pet again for presence outside the window? | Product | No (out of scope; it was removed deliberately). |
| Q4 | `held` — give it a producer (drag of the pet mark) or deprecate it? | Design | Producer: dragging the home badge plays `held`. |
