---
status: Draft
owner: "GVRO"
reviewers: ["Tech Lead"]
updated_at: "2026-12-27"
feature_size: "S"
---

# Spec — nelson-custom-pet

> **Backlog:** BL-006 in [ideas.md](../../backlog/ideas.md).
> **Reference modules / docs:** `docs/pets.md`, `dodaios/ui/pets/manifest.py`, `scripts/pets/build_pets.py`, `scripts/pets/designs/nox.py`, `dodaios/society/companion.py`, `dodaios/ui/web/frontend/src/components/society/companion/appearance.ts`, `tests/unit/ui/pets/test_builtin_pets.py`.

## 1. Context

The owner requested a custom animated pixel-art pet named **Nelson** in the hooded monochrome chibi-coder style, selectable in **Settings -> My Pets** alongside the existing built-in pets and usable as an agent companion look.

The repository ships built-in pets as deterministic 48 x 48 RGBA sprite sheets generated from procedural Python modules under `scripts/pets/designs/<id>.py` via `scripts/pets/build_pets.py`. `tests/unit/ui/pets/test_builtin_pets.py` regenerates every built-in pet and asserts pixel-for-pixel equality, complete state coverage (all 10 `PET_STATES`), renderer conventions (idle blink accent, 4 distinct talking frames), and 4–12 one-shot idle/work acts.

## 2. Goals

- Ship **Nelson** (`id = "nelson"`) as a built-in `jarvis-pet/1` pet with all 10 standard animation states and 6 one-shot acts (`cape_gust`, `peekaboo`, `look_around`, `nod_off`, `work_turbo`, `work_sip`).
- Give Nelson an unmistakable silhouette and palette: deep midnight-indigo/obsidian cloak and pointed hood with crisp ice-white rim, signature bright cyan scarf/collar trim with a warm gold star clasp, expressive round white eyes, and a glowing cyan-emblem laptop during `working`.
- Keep backend and frontend built-in pet registries in parity (`companion.py`, `appearance.ts`, `build_pets.py`, `test_builtin_pets.py`).

## 3. Non-goals

- Changing `DEFAULT_PET_ID` (stays `"dodaios"`).
- Changing the user's currently configured `[ui] pet_id` in `dodaios.toml` without explicit approval.
- Adding new API routes, config fields, database tables, or custom UI panels.

## 4. User stories

### US-01: Pick Nelson in My Pets

**As the** owner
**I want** Nelson to appear as an animated built-in pet under Settings -> My Pets
**So that** I can select Nelson for the assistant or assign Nelson to any agent

### US-02: Readable animations across every state

**As the** owner
**I want** Nelson to animate clearly across idle, listening, thinking, talking, success, error, sleeping, working, searching, and held states plus idle/work flourishes
**So that** the pet reflects live assistant activity accurately at small and large sizes

## 5. Acceptance criteria

### AC-01 (US-01) — manifest & format

`dodaios/ui/pets/builtin/nelson/pet.json` conforms to `jarvis-pet/1`, `id == "nelson"`, `name == "Nelson"`, `frame_size == 48`, description ends with `.` and is at most 140 characters, and no pixel uses the exact magenta `COLOR_KEY`.

### AC-02 (US-02) — state & act completeness

All 10 `PET_STATES` are drawn (none borrowed via fallback), every frame has opaque pixels, every state's frame 0 differs from `idle` frame 0, `idle` ends with a 1-frame blink accent (`accent_frames == 1`, `accent_every >= 2`), `talking` has 4 mutually distinct frames, and 6 one-shot acts exist in `acts.png` (8 frames each, non-empty, moving).

### AC-03 (US-01) — deterministic generation

Re-running `scripts/pets/build_pets.py` into a temp directory reproduces identical pixels for `sheet.png` and `acts.png` and byte-identical `pet.json`.

### AC-04 (US-01) — parity

`"nelson"` is listed in `DESIGN_MODULES` (`scripts/pets/build_pets.py`), `DEFAULT_PETS` (`dodaios/society/companion.py` and `frontend/src/components/society/companion/appearance.ts`), and `EXPECTED_PETS` (`tests/unit/ui/pets/test_builtin_pets.py`).

## 6. Test plan

| Test | Covers | Command |
|---|---|---|
| Built-in pet completeness, conventions, acts, and generator pixel match | AC-01, AC-02, AC-03, AC-04 | `pytest tests/unit/ui/pets/test_builtin_pets.py` |
| Pet loader, manifest, store, icon, fastpath, routes, config | AC-01, AC-04 | `pytest tests/unit/ui/pets/ tests/unit/ui/test_pets_routes.py tests/unit/core/test_pet_config.py` |
| Companion registry parity (Python + TS) | AC-04 | `pytest tests/unit/society/` + `vitest run src/components/society/companion/` |
| Frontend pet rendering & My Pets view | AC-01, AC-04 | `vitest run src/components/pets/ src/views/PetsView.test.tsx` + `tsc -b` |
| Static gates & hygiene | repo rules | `python scripts/ci/run_gates.py --base origin/main` + `ruff check` + `git diff --check` |
