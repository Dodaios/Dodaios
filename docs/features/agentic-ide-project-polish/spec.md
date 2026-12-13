---
status: Draft
owner: "GVRO"
reviewers: ["Tech Lead"]
updated_at: "2026-12-13"
feature_size: "M"
---

# Spec — agentic-ide-project-polish

## 1. Context and evidence

The owner uses the Agentic IDE daily and asked for three fixes in one request
(2026-12-13):

1. **Project thread history is too long.** The sidebar lists every thread of a
   project; long projects bury the recent work. The owner asked for a staged
   fold — 3 threads first, then 5, then 15 — always with a "show more" way to
   keep expanding.

   Evidence: `dodaios/ui/web/frontend/src/components/agentic/threads/ThreadTree.tsx`
   folds each project's thread list at `FOLDED_COUNT = 20` behind a boolean
   `showAll[project.id]` map; the toggle renders `ide_threads.show_more`
   (`{count}` = hidden rows) / `ide_threads.show_less` (lines ~579, ~702-706).
   The fold applies only to the per-project list (`list === "project"`); the
   Pinned section and the Archived fold are separate and stay as they are.

2. **The project start screen shows the default Dodaios mark while loading.**
   The owner wants the project's start/home view — the first screen a project
   shows while it loads — to play their pet (NELSON) instead: happy,
   stretching, looking from one side to the other.

   Evidence: the pet system already exists. `PetMark` / `PetFigure` /
   `PetMotion` render the active pet (`useActivePet()`), falling back to an
   empty box until the pets API answers; sprite pets live in
   `dodaios/ui/pets/builtin/<id>/` (`pet.json` + `sheet.png`), motion pets add
   poster+video clips with gestures. `MascotGigi` carries idle actions
   ("look-left"/"look-right") that match the requested behaviour. The exact
   component that today renders the static default mark on the project start
   screen is pinned during implementation against the running app (the fold
   lives in the Agentic IDE project start/draft surface; see sad.md).

3. **Devin offers "full-access", which does not exist for it.** Devin's only
   no-approval mode is `bypass`; the owner wants "full-access" gone everywhere
   it can appear for a Devin thread.

   Evidence: `dodaios/agent_chat/permissions.py` already models this correctly
   — `_DEVIN` ladder is `ask / plan / accept-edits / smart / bypass`
   (lines ~228-246), `_LADDERS["devin-cli"|"devin-cloud-cli"] = (_DEVIN,
   "ask")` (lines ~331-332), and `normalize_permission` has a dedicated Devin
   branch that snaps any foreign mode to the Devin default (lines ~484-487).
   `test_devin_modes.py` covers `normalize_permission("devin-cli",
   "full-access", source="codex-cli") == "ask"`. The catalog
   (`dodaios/ui/web/agent_chat_routes/catalog.py:183`) builds
   `permission_modes`/`default_permission_mode` from the ladder, and
   `_DEVIN_PICKS` (`dodaios/workspace/agents.py:513-517`) offers only the
   `bypass` launch arg. The remaining leak is read-side: draft/session
   restores copy `permission_mode` raw — `ThreadColumns.tsx:173`,
   `ContextHandoverDialog.tsx:93,144`, `agentChatDraft.ts`
   (`draftFromSession`), and `store/agentChat.ts` `setDraft` (~line 973)
   accept `patch.permissionMode` without folding onto the provider's ladder.
   A Devin thread whose stored or hand-carried mode is `full-access` can
   therefore still display or resend it.

## 2. Problem and users

- **Long histories.** A project with dozens of threads forces scrolling past
  stale conversations to reach the live ones; the current single fold at 20
  still shows too many rows at once and the expand/collapse jump is coarse.
- **Generic loading.** The project start screen shows a static brand mark
  while the project loads; the owner wants the app's living pet there — the
  same companion shown elsewhere — relaxed, happy and glance-around, which
  also signals "still loading" better than a logo.
- **Wrong Devin mode.** "Full access" is Codex/OpenCode/Kimi/API wording.
  Showing it on a Devin thread misstates what the runner will do and can
  carry a meaningless mode into the session payload.

Users: the owner (primary), and every Dodaios user with the Agentic IDE —
all three changes are generic, not maintainer-specific.

## 3. Goals

1. Per-project thread lists open folded in stages — **3 → 5 → 15 → all** —
   with a persistent "show more" affordance that advances one stage per
   click, and a way back to the folded state.
2. The project start/home screen renders the **active pet** (the user's own
   pet selection — NELSON for the owner) animated while the project loads:
   idle/happy motion including look-left/look-right, using the existing pet
   rendering stack; no hard-coded pet id.
3. No UI path offers, displays, or submits `full-access` (or any mode outside
   the Devin ladder) for `devin`/`devin-cloud` providers; stale stored values
   fold onto the Devin ladder on read.

## 4. Non-goals

- Changing the Devin CLI's flags or the `_DEVIN` ladder contents.
- Changing fold behaviour of Pinned, Archived, team rows, or other surfaces
  (`AgentsOverview.tsx` `SHOWN_THREADS` is a different board and stays).
- Persisting a migration of stored session rows; folding happens at read
  time.
- Hard-coding the pet "nelson"; the feature uses the active-pet system so it
  works for every user (repo rule: works for every user, not the
  maintainer's setup).
- Adding new pet assets; if the active pet lacks a stretch/look-around clip,
  the sprite idle row / existing gestures carry the motion.

## 5. User stories and acceptance criteria

### US-1 — Staged project thread fold

As a person with a long project history, I see only the 3 most recent
threads when I open a project, and each "show more" reveals the next stage
(5, then 15, then everything), so the sidebar stays short until I ask for
more.

- [ ] A project's thread list initially renders at most **3** thread rows
      (day lines and team/draft rows aside, as today).
- [ ] While hidden threads remain, a "show more" row shows the count still
      hidden and advances the limit to the next stage: 3 → 5 → 15 → all.
- [ ] After the last stage, the control offers "show less" and returns the
      list to the first stage (3).
- [ ] Stage state is per project and survives re-renders; opening/closing the
      project folder does not reset it, and newly arrived threads do not
      silently collapse an expanded list.
- [ ] Pinned threads, the Archived fold, drag-reorder, rename, and the
      open-thread day breaks behave exactly as before within the visible
      slice.
- [ ] i18n: existing `ide_threads.show_more` / `show_less` keys are reused;
      any new key ships in every locale catalog.

### US-2 — Active pet on the project start screen

As the owner, when I open a project and its start screen loads, I see NELSON
(my pet) happy, stretching and looking side to side instead of the static
Dodaios mark.

- [ ] The project start/home loading surface renders the **active pet** via
      the existing pet stack (`PetMark`/`PetFigure`/`PetMotion` +
      `useActivePet()`), at a size appropriate to the surface.
- [ ] The pet plays its idle/reactive motion (look-left/look-right, happy or
      stretch gesture where the pet's assets provide one) for as long as the
      load state lasts; motion pets use their clip pipeline, sprite pets
      their sheet row.
- [ ] While the pets API has not answered, the surface shows the same
      graceful placeholder the pet components already define (no layout
      jump, no static Dodaios mark).
- [ ] Reduced-motion users get the pet's static/first frame, per the pet
      components' existing motion-safe behaviour.
- [ ] No pet id is hard-coded; the owner's NELSON appears because it is their
      active pet.

### US-3 — Devin never shows "full-access"

As a person picking Devin's access mode, I only ever see Devin's own modes
(ask / plan / code / smart / bypass); a stale "full-access" can neither
display nor be sent for a Devin thread.

- [ ] The Devin access picker lists exactly the `_DEVIN` ladder modes.
- [ ] Restoring a draft or session whose stored `permission_mode` is foreign
      (e.g. `full-access` from Codex) folds it onto the Devin ladder
      (`normalize_permission` semantics: foreign modes → Devin default `ask`,
      Devin-native modes preserved) before it reaches the picker or the
      session payload.
- [ ] `setDraft` provider switches keep the existing reseat-to-default
      behaviour; a `permissionMode` patch that arrives with or after a
      provider change is folded, not trusted raw.
- [ ] Backend remains the guard: `create_session`/`normalize_permission`
      continues to snap foreign modes for `devin-cli`/`devin-cloud-cli`.
- [ ] Regression tests cover: catalog output for both Devin runners contains
      no `full-access`; draft/session restore paths fold foreign modes; the
      existing `test_devin_modes.py` assertions still pass.
