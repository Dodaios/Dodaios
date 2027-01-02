# Pets

A pet is an animated pixel-art companion. Pets live in the app: the active pet
is how the app draws the assistant, an agent can wear any pet, and the user
can draw their own. Users pick and create pets under **Settings → My Pets**.

Pets are not shown on the desktop any more. The desktop overlay styles `pet`
and `mascot` were removed (2026-11-14); an install that still has
`[ui] orb_style = "pet"` or `"mascot"` loads the Dodaios Bar instead
(`dodaios.ui.overlay_styles.LEGACY_STYLE_ALIASES`). The desktop overlay is the
bar, the voice orb or nothing (`docs/dodaios-bar.md`).

## Where pets appear

- **The assistant's mark.** The active pet (`[ui] pet_id`) is the figure the
  app draws for the assistant (`PetMark`, the onboarding guide, the
  assistant's swatch). An id that no longer exists on disk, and the old
  `"none"` an earlier install may have saved, are drawn as the default pet,
  Gigi.
- **Worn by an agent.** In an agent's look dialog (*Companion → Look →
  Pet*) any pet from My Pets can replace the agent's shape. It is stored as
  `companion.pet` in the agent's avatar JSON (`dodaios/society/companion.py`,
  mirrored by `components/society/companion/appearance.ts`) and drawn by
  `CompanionMark` wherever the agent appears: roster, chats, mentions, the
  bot stage (each scene plays a pet row, `PET_STATE` in
  `botStage/scenes.ts`), and the live line of its routine traces. The agent's
  colour stays for its chat bubbles. A pet that does not exist on this
  machine (deleted, or drawn on another one) shows the shape again; a shared
  agent template keeps a built-in pet and drops a drawn one.

## States

The vocabulary lives in `dodaios/ui/pets/states.py` (a module with no imports)
and is mirrored in `frontend/src/lib/petStates.ts`; a parity test keeps them
equal. A state is one animation row of a pet:

| State | Meaning |
|---|---|
| `idle` | nothing is happening |
| `listening` | the assistant hears the user |
| `thinking` | the assistant works out an answer |
| `talking` | the assistant speaks |
| `success` (one-shot, 1.5 s) | something the user asked for worked |
| `error` (one-shot, 2 s) | something failed |
| `sleeping` | a long quiet stretch |
| `working` | a step that changes, sends or runs something |
| `searching` | a step that looks something up |
| `held` | the pet is picked up |

Where the app draws a pet, it picks the state from what it shows (an agent's
routine trace, a bot-stage scene, the assistant's turn). A pet whose sheet has
no row for a state borrows one: `working` -> `thinking`, `searching` ->
`working`, `held` -> `listening`, and every chain ends at `idle`
(`STATE_FALLBACKS`).

## Sprite format `jarvis-pet/1`

A pet is a folder with two files:

```text
<pet-id>/
  pet.json    manifest
  sheet.png   sprite sheet (RGBA, real transparency)
```

The sheet is a grid of square cells. `frame_size` is 32, 48 or 64 source
pixels. Each state is one row with up to eight frames. By convention the rows
follow the order of `PET_STATES`: `idle`, `listening`, `thinking`, `talking`,
`success`, `error`, `sleeping`, `working`, `searching`, `held`. The last three
rows are optional for user-made pets (a 64 px sheet has room for only eight
rows); the missing ones fall back as described under *States*.

```json
{
  "format": "jarvis-pet/1",
  "id": "gigi",
  "name": "Gigi",
  "description": "The Dodaios ghost, eight bits tall.",
  "frame_size": 48,
  "sheet": "sheet.png",
  "animations": {
    "idle":      {"row": 0, "frames": 8, "fps": 6, "loop": true,
                  "accent_frames": 1, "accent_every": 3},
    "listening": {"row": 1, "frames": 6, "fps": 8, "loop": true},
    "thinking":  {"row": 2, "frames": 8, "fps": 8, "loop": true},
    "talking":   {"row": 3, "frames": 4, "fps": 10, "loop": true},
    "success":   {"row": 4, "frames": 8, "fps": 10, "loop": false},
    "error":     {"row": 5, "frames": 6, "fps": 9, "loop": false},
    "sleeping":  {"row": 6, "frames": 6, "fps": 3, "loop": true}
  }
}
```

Row conventions:

- **Accent frames.** `accent_frames` (optional) marks the last cells of a
  looping row as an accent, such as a blink, that plays only on every
  `accent_every`-th pass. The built-in idle rows breathe on seven cells and
  blink on the eighth every third breath.
- **Talking by voice.** The `talking` row is ordered by mouth openness, from
  closed to widest, so a renderer with a live output level can pick the frame
  from that level.
- **Idle acts.** A built-in pet may ship little one-shot scenes on a second
  sheet, declared next to the animations: `"acts_sheet": "acts.png"` and
  `"acts": {"fire": {"row": 0, "frames": 8, "fps": 9}, ...}` (1-24 character
  slugs, at most 12 acts, one row each, always one-shot). A user upload is a
  single sheet, so the store drops `acts` from an uploaded `pet.json`.

Rules the loader enforces (`dodaios/ui/pets/manifest.py`):

- `format` must be `jarvis-pet/1`; `id` matches `^[a-z0-9][a-z0-9-]{0,31}$`
  (built-in) or `^u[0-9a-f]{16}$` (user-created).
- `name` is 1–40 characters, `description` at most 140.
- `idle` is required. A missing state borrows another row through
  `STATE_FALLBACKS` (for example `sleeping` → `idle`).
- `frames` is 1–8, `fps` is 1–12, and every referenced cell lies inside the
  sheet. The sheet is at most 512 × 512 pixels and 2 MB.
- Transparency is binary: a pixel is either opaque or gone (alpha ≥ 128
  counts as opaque). The loader nudges any exact-magenta (`#FF00FF`) sprite
  pixel to `#FE00FE`, so a colour-keyed renderer never punches a hole in it.

Built-in pets live in `dodaios/ui/pets/builtin/<id>/` and are generated from
pixel data by `scripts/pets/build_pets.py` (deterministic; a test checks the
committed PNGs match the script). User-created pets live in
`<data dir>/pets/<u…id>/`.

### Built-in pets

| Id | Name | Idea |
|---|---|---|
| `gigi` | Gigi | The Dodaios ghost in brand black and white: it floats, cups its hands to listen, scans while it thinks, its bands light up as it talks, its bits burst on success, it glitches on errors and its tail fades out asleep (default) |
| `miso` | Miso | A cat: ears up while listening, curls up to sleep |
| `brew` | Brew | A teapot: steams while thinking, whistles while talking |
| `bolt` | Bolt | A battery: charges while thinking, sparks on success, runs flat asleep |
| `mochi` | Mochi | A jelly blob that wobbles while listening |
| `shelly` | Shelly | A snail: the shell spins while thinking, it withdraws to sleep |
| `ember` | Ember | A baby dragon: smoke rings while thinking, a fire breath on success, a sooty cough on errors, naps in its eggshell |
| `cocoa` | Cocoa | A chocolate Labrador puppy: tilts its head to listen, digs while it works, sniffs along a scent trail while searching, does zoomies on success, droops its ears on errors and naps in its dog bed |
| `dodaios` | Dodaios | The hooded figure of the logo in black and white: the hood's tip perks up to listen and droops asleep, three dots hop beside it while it thinks, the cape trails a hop on success, it types on a laptop at its feet, and hangs by the hood with dangling feet when it is carried |
| `pip` | Pip | A penguin chick in grey fluff: taps its beak to think, shivers on errors, belly-slides and tucks its beak in to sleep |
| `hazel` | Hazel | A red squirrel: tufted ears perk to listen, holds an acorn while thinking, flicks one up on success, naps inside her tail |
| `otto` | Otto | A sea otter: cracks a clam on its belly while thinking, does a backflip on success, sleeps floating on its back |
| `nox` | Nox | A little owl: turns its head to listen, wears reading glasses to work, spreads its wings on success, ruffles on errors |
| `kiko` | Kiko | An axolotl: gill fronds fan out to listen and glow while it thinks, droop on errors, floats asleep among bubbles |
| `inky` | Inky | An inkwell with a quill for a tuft: the quill taps while thinking and scribbles while working, ink blots on errors |
| `toasty` | Toasty | A retro toaster: the slots glow while thinking, the toast pops on success, burns and smokes on errors |
| `cassie` | Cassie | An 80s cassette: the reels are its eyes and spin while thinking, music notes while talking, tape spaghetti on errors |
| `sprout` | Sprout | A plant spirit: a leaf unfurls while thinking, a flower blooms on success, the leaves wilt on errors and fold to sleep |
| `flick` | Flick | An original house elf: huge ears shoot up to listen and droop on errors, scrubs while working, sleeps under its ears |
| `aurelia` | Aurelia | An original princess in an emerald gown: tilts her head to listen, writes letters with a quill, twirls on success |

## Motion format `jarvis-motion/1`

A motion pet is a pet drawn from footage instead of pixels: a still poster
plus short video clips, and a table that says which clip plays in which
state. It exists so a person can make the assistant look like any character,
their own face included, from clips made anywhere. Nothing in the app is
named after a particular clip: the table is data, so another set of clips,
with other names, lengths and states left out, needs no code change.

```text
<u…id>/
  pet.json      manifest
  poster.png    the still (re-encoded by the app, at most 512 px)
  clip-0.mp4    clips, MP4 or WebM, named by the app
  clip-1.webm
```

```json
{
  "format": "jarvis-motion/1",
  "id": "u0123456789abcdef",
  "name": "Me",
  "description": "",
  "poster": "poster.png",
  "frame": "circle",
  "min_motion_px": 32,
  "focal": [0.5, 0.35],
  "zoom": 1,
  "motions": {
    "idle":    {"file": "clip-0.mp4", "loop": true},
    "working": {"file": "clip-1.webm", "loop": true, "focal": [0.35, 0.3], "zoom": 1.6},
    "success": {"file": "clip-2.mp4", "loop": false, "max_ms": 4000}
  },
  "clip_labels": {"clip-0.mp4": "blink.mp4", "clip-1.webm": "typing.webm"}
}
```

- **States.** The same vocabulary and fallback chain as a sprite (`idle` is
  required, a missing state borrows through `STATE_FALLBACKS`). One clip may
  serve several states.
- **Looping.** `success` and `error` default to one-shot, everything else
  loops. A one-shot stops at its end or at `max_ms` (300–30000, default
  6000), whichever comes first, then the `idle` clip plays until the state
  changes. A newer state always replaces a playing clip at once.
- **Framing.** A mark is a square box; `frame` (`circle`, `rounded`,
  `square`) shapes it. `focal` is the point of the footage kept in view (two
  fractions of width and height) and `zoom` (1–4) enlarges around it. Both
  can be set for the whole pet and overridden per clip, so a full-body clip
  can still show a face in a small circle.
- **Small marks and reduced motion.** Below `min_motion_px` (default 32,
  0 = always move) a mark shows the poster. With reduced motion requested,
  every mark shows the poster and no video element is created. A clip that
  fails to load or decode leaves the poster; a poster that fails leaves the
  pet's initial. Off-screen marks drop their video.
- **Clip names.** The store names every clip file itself (`clip-0.mp4`, and
  `clip-<nonce>-<n>.mp4` for a clip added by an edit), never after the
  upload. `clip_labels` (optional) keeps the name the person knows each clip
  by: the uploaded file name, or whatever they type in the edit dialog. A
  label is display text only, never a path; control characters are dropped
  and it is cut to 80 characters. An edit that sends no label for a kept
  clip keeps its old one; a label for a clip no state uses is dropped.
- **Private by construction.** Only user-created pets may use the format; a
  built-in pet cannot. User pets live in the data directory, never in the
  repository or a release, and logs name only the pet id. The format is
  user content, not a way to ship a likeness with the app.
- **Where it shows.** Everywhere a pet shows (`PetFigure` draws both
  formats). The Verse's 3D companion needs a sprite sheet, so a motion pet
  walks the Verse as Gigi.

Rules the loader and store enforce (`dodaios/ui/pets/motion.py`,
`store.py`): clip names match `^[a-z0-9][a-z0-9_-]{0,31}\.(mp4|webm)$` and
must exist in the folder; at most 10 clips of 8 MB each; an uploaded clip
must open like an MP4 (`ftyp` box) or WebM (EBML) container and is stored
as sent (the app has no video encoder), then only ever served with its
fixed media type and `nosniff`; the poster is decoded (PNG, JPEG or WebP,
EXIF-rotated) and re-encoded as PNG.

## The app icon

With **Use as app icon** on (My Pets, `[ui] pet_app_icon`), the running app
shows the active pet's face where it would show the product icon: the
taskbar or Dock button, the title bars and the tray at rest.

- **The picture.** A motion pet gives its poster, cropped the way the marks
  crop it (cover, then the pet's zoom around its focal point) and cut to its
  frame; a sprite pet gives its first idle cell, enlarged with hard pixel
  edges. `dodaios/ui/pets/app_icon.py` draws it once into
  `<DATA_DIR>/app-icon/<id>-<digest>.ico` and `.png`; the digest covers
  `pet.json` and the source image, so an edited pet gets a new file.
- **Where it applies.** `dodaios/ui/app_icon.py` chooses between the pet and
  the product icon and, while the face is the icon, names its `.ico` in
  `<DATA_DIR>/app-icon/active.json`. Every process that touches the shell
  reads that record (`dodaios/desktop_shell/active_icon.py`): the Start-Menu
  shortcut and taskbar pins, the per-window relaunch icon, title bars, tray
  and Dock.
- **Why the shortcut.** Windows draws a taskbar button with the icon of the
  Start-Menu shortcut that carries the window's AppUserModelID, whatever the
  window itself says, and reads it only when it creates the button. So a change
  of the setting, the active pet or its poster rewrites the shortcut and then
  moves the app's windows to a passing ID and back, which makes the taskbar
  create the button again (it reappears at the end of the taskbar). macOS
  switches the Dock icon at once; a Linux window manager reads a window's icon
  when the window is created, so the title bar there follows at the next start.
- **What keeps the product icon.** The desktop shortcut, the branded launcher
  and the Linux `.desktop` entry, and a packaged build whose installer owns the
  shell entries. A dev or other secondary instance keeps its own icon, since
  that icon is how the two apps are told apart.

## Adding a pet

- **From video:** Settings → My Pets → Create from video. Add clips, frame
  each one (zoom and focus), pick a clip for idle and for any other state,
  and choose a shape. The poster is the idle clip's first frame unless an
  image is chosen.
- **As a user:** Settings → My Pets → Create pet. Upload a sheet in the
  layout above (a template PNG is offered for download), add a name and a
  one-sentence description, optionally a `pet.json`. Without a manifest the
  rows are read in `PET_STATES` order and the frame count per row is the
  number of non-empty cells.
- **As a developer:** add a builder to `scripts/pets/build_pets.py`, run it,
  and commit the generated folder. The parity and completeness tests require
  every built-in pet to provide all ten states.

## Interfaces

### Events (`dodaios/core/events.py`)

- `PetChanged(pet_id, source)`: published by the pets routes after a new
  active pet is on disk; `useWebSocket` turns it into a refetch of the pets
  query, so every open window redraws its pets.

### Configuration

| Key | Default | Meaning |
|---|---|---|
| `[ui] pet_id` | `gigi` | The active pet (built-in id or `u…` id) |
| `[ui] pet_app_icon` | `false` | Show the active pet's face as the running app's icon (see "The app icon") |

The removed desktop pet's keys (`[ui] pet_scale`, `pet_bubble`,
`pet_strip_always`, `orb_mascot_path`, `[trigger] hotkey_pet_toggle`) still
load from an old `jarvis.toml` and are ignored.

### REST (`dodaios/ui/web/pets_routes.py`)

| Method and path | Body / result |
|---|---|
| `GET /api/pets` | `{active, pets: [{id, name, description, builtin, kind, frame_size, animations, sheet_url, motion?}]}`; `kind` is `sprite` or `motion`. A motion pet has `frame_size` 0, no animations, an empty `sheet_url` and `motion: {poster_url, frame, min_motion_px, focal, zoom, states: {<state>: {clip, url, loop, max_ms, from, focal, zoom}}}` with every state resolved |
| `GET /api/pets/{id}/sheet.png` | The sprite sheet (404 for a motion pet) |
| `GET /api/pets/{id}/media/{name}` | A file the pet's manifest lists (a motion pet's poster and clips, a sprite's sheets); anything else is 404 |
| `POST /api/pets/motion` | multipart: `poster` (image), `clips` (repeated, MP4/WebM), `motions` (JSON `{motions: {<state>: {clip: <index>, loop?, max_ms?, focal?, zoom?}}, frame?, focal?, zoom?, min_motion_px?}`), `name`, `description` → the new pet; body capped at 48 MB |
| `GET /api/pets/template.png` | The empty sprite-sheet template (48 px cells, rows in state order) |
| `PUT /api/pets/app-icon` | `{enabled}` → saves `[ui] pet_app_icon` and puts the icon on the open windows and the tray; 409 on a dev instance |
| `PUT /api/pets/active` | `{pet_id}` → saves `[ui] pet_id`, publishes `PetChanged`; `"none"` is refused; 409 on a dev instance (both instances share one `jarvis.toml`) |
| `POST /api/pets` | multipart: `sheet` (PNG), `name`, `description`, optional `manifest` (JSON), optional `frame_size` → the new pet |
| `DELETE /api/pets/{id}` | user-created pets only; deleting the active pet makes the default pet active |

Every route is also a `dodaios api pets <op>` command (CLI-first contract).
