# Looks

A look is an optional visual that takes the voice orb's place in the app: an
animation that reacts to what Dodaios does (listening, thinking, speaking) and
to how loud the microphone and the voice are. Looks come from the Community
Marketplace; Dodaios ships one example, **Pulse Ring**
(`dodaios/looks/builtin/pulse-ring`).

A look can only draw. It runs in a sandboxed frame that loads nothing from the
network and has no access to the app's API, no cookies and no storage. The app
sends it the voice state and the audio levels, and nothing else.

In a browser that does not know the `Connection-Allowlist` header (Chromium 156
and the app's own window do), a script that means to can still look up a host
name or open a WebRTC connection, and so pass on the voice levels. Pick looks
from people you trust.

## The pack

A look is one folder whose name is its id:

```
pulse-ring/
  look.json      the manifest
  index.html     the entry page
  preview.svg    the picture the marketplace shows
  ...            scripts, styles, images, 3D models the page loads
```

`look.json` (format `dodaios-look/1`, checked by `dodaios/looks/manifest.py`):

| Field | Required | Rule |
|-------|----------|------|
| `format` | yes | `"dodaios-look/1"` |
| `id` | yes | 2–48 lowercase letters, digits, dashes; equals the folder name; not `orb`, `none`, `default` |
| `name` | yes | up to 40 characters |
| `description` | no | up to 200 characters |
| `author` | yes | up to 60 characters |
| `version` | yes | `MAJOR.MINOR.PATCH` |
| `license` | yes | SPDX id, for example `Apache-2.0` or `Apache-2.0 AND CC-BY-4.0` |
| `entry` | no | relative path to an `.html` file, default `index.html` |
| `preview` | yes | relative path to a `.png`, `.jpg`, `.webp` or `.svg` file |
| `attribution` | no | credit line shown with the look, up to 200 characters |
| `homepage` | no | an `https://` link |
| `settings` | no | up to 32 declarative controls (`range`, `color`, `boolean`, `select`) rendered and persisted by Dodaios |

Limits of the whole pack (`dodaios/looks/loader.py`):

- at most 64 MB unpacked and 300 files (`look.json` at most 32 KB);
- file kinds: html, js, mjs, css, json, txt, md, png, jpg, jpeg, webp, svg,
  glb, gltf, bin, ktx2, hdr, woff2, wasm;
- file names use letters, digits, `_`, `.` and `-`, at most five folders deep;
- no links.

For 3D assets, ship plain `.glb` models (or Draco/Meshopt-compressed `.glb`
with bundled `.wasm` decoders and `.ktx2`/`.webp` textures). Standard zip
compression already shrinks `.glb` archives well below the 32 MB download cap.

A pack that breaks a rule is not listed, and the reason is logged.

## Declarative settings (optional)

Because a look runs without pointer input or storage, a look that wants user
controls (ring speed, glow intensity, colors, presets) declares them in
`look.json` under `settings`. Dodaios renders the controls in a
popover beside the look, persists the user's choices, offers a one-click reset to
defaults, and sends the values to the frame:

```json
"settings": [
  {
    "key": "ring1_speed",
    "type": "range",
    "label": "Ring 1 speed",
    "labels": { "de": "Ring 1 Geschwindigkeit" },
    "group": "Rings",
    "groups": { "de": "Ringe" },
    "min": 0,
    "max": 3,
    "step": 0.1,
    "default": 1.0
  },
  {
    "key": "core_color",
    "type": "color",
    "label": "Core color",
    "default": "#38bdf8"
  },
  {
    "key": "pulsate",
    "type": "boolean",
    "label": "Pulsate",
    "default": true
  },
  {
    "key": "preset",
    "type": "select",
    "label": "Preset",
    "options": [
      { "value": "calm", "label": "Calm", "labels": { "de": "Ruhig" } },
      { "value": "vivid", "label": "Vivid", "labels": { "de": "Lebhaft" } }
    ],
    "default": "calm"
  }
]
```

## Positioning and resizing

Dodaios handles moving and resizing the look outside the sandbox: users can drag
the floating voice bubble or the voice-stage look to any position and scroll
with the mouse wheel to resize it, and Dodaios remembers both across sessions.
The look only needs to fill its viewport (`100%` width and height) and react to
`resize` events.

## Where looks live

- built-in: `dodaios/looks/builtin/<id>/`
- installed: `<DATA_DIR>/looks/<id>/`

A built-in look wins over an installed one with the same id.

Installing a look does not switch it on, and the app has no picker for looks any
more. Switch to one with `PUT /api/looks/active` and `{"id": "<look id>"}`
(`dodaios api looks put-active`), and back to the orb with the id `orb`.

## Messages

The page talks to the app with `postMessage`. Every message is an object with
a `type`.

From the app to the look:

| `type` | Fields | When |
|--------|--------|------|
| `look:init` | `format`, `state`, `reducedMotion`, `locale`, `settings` | once, after the page has loaded |
| `look:state` | `state` | the voice state changed |
| `look:levels` | `input`, `output` (0–1) | about 30 times a second while a conversation runs |
| `look:settings` | `settings` | the user changed or reset a declarative look setting |
| `look:locale` | `locale` | the app's UI language changed |

`state` is one of `idle`, `connecting`, `listening`, `thinking`, `speaking`,
`paused`, `error`. A look must treat an unknown state like `idle`.
`reducedMotion` is true when the user asked the system for less motion; a look
should then keep still apart from the voice level.
`locale` is the active UI language code (for example `"en"`, `"de"`).
`settings` is an object mapping each declared setting `key` to its current value
(empty `{}` when the look declares no settings).

From the look to the app:

| `type` | When |
|--------|------|
| `look:ready` | once the page can draw |

A look that does not send `look:ready` within five seconds, or whose page
fails, is replaced by the voice orb.

## What a look cannot do

- load anything from the network: scripts, models and fonts must be in the pack;
- call the app's API, read the user's data, keys or files;
- open windows, pop-ups or dialogs, or navigate the app or its own frame;
- use the microphone or the camera: the levels come from the app.

## From the marketplace

A look is published as a zip archive of its pack (at the zip's root or in one
top folder). The registry's `index.json` lists it under `looks`:

| Field | Rule |
|-------|------|
| `name` | the look id; the pack's `id` must be the same |
| `archive_url` | https on `github.com`, `objects.githubusercontent.com`, `release-assets.githubusercontent.com`, `raw.githubusercontent.com` or `dodaios.github.io` |
| `sha256` | the archive's SHA-256, pinned by the registry |
| `size_bytes` | the archive's size, at most 32 MB |
| `preview_url` | optional, same hosts; any other host is dropped |
| `title`, `description`, `publisher`, `version`, `license`, `attribution`, `source_url` | shown on the entry's page |

Installing (`POST /api/marketplace/community/install/<name>`,
`dodaios/looks/install.py`) downloads over https from those hosts only,
checks the SHA-256, refuses links, unsafe names, more than 300 files or more
than 64 MB unpacked, checks the pack like a built-in one and moves it into
`<DATA_DIR>/looks/<id>` with one rename. A name a built-in look owns is
refused. Removing it (`DELETE` on the same route) puts the orb back if it was
the active look. A look entry that breaks a rule is dropped from the feed
alone; the rest of the index stays.

## Making a look

1. Copy `dodaios/looks/builtin/pulse-ring` and rename the folder.
2. Set your own `id`, `name`, `author` and `license` in `look.json`.
3. Draw in `index.html`: canvas, WebGL or SVG. Libraries such as Three.js go
   into the pack as files.
4. Keep the background transparent; the app draws the surface behind it.
