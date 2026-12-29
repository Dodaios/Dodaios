# Brand Guidelines

The visual language of Dodaios: a neutral, cool charcoal interface with one restrained
accent, the hooded-figure logo, and a distressed wordmark. The goal is *confident and engineered*,
never noisy or playful.

<p align="center">
  <img src="../assets/brand/dodaios-logo.png" alt="Dodaios logo" width="160" />
</p>

## Color

Light is pure neutral: every surface, rim and ink is `r = g = b`. Dark is a cool charcoal
with 5 % saturation (hue 220). Elevation is a surface colour lighter than the one under it
(sidebar → canvas → card → popover), never a shadow. One accent (blue) marks links, focus rings, the active nav row, selected
states, progress bars and informational status. Green, amber and red are status only.

| Role | Dark | Light |
|---|---|---|
| Canvas (`--background`) | `#161718` ![](https://img.shields.io/badge/_-161718?style=flat-square&labelColor=161718) | `#FFFFFF` ![](https://img.shields.io/badge/_-FFFFFF?style=flat-square&labelColor=FFFFFF) |
| Sidebar (`--sidebar`) | `#111213` ![](https://img.shields.io/badge/_-111213?style=flat-square&labelColor=111213) | `#FAFAFA` ![](https://img.shields.io/badge/_-FAFAFA?style=flat-square&labelColor=FAFAFA) |
| Card (`--card`) | `#1F2123` ![](https://img.shields.io/badge/_-1F2123?style=flat-square&labelColor=1F2123) | `#FFFFFF` ![](https://img.shields.io/badge/_-FFFFFF?style=flat-square&labelColor=FFFFFF) |
| Popover (`--popover`) | `#222325` ![](https://img.shields.io/badge/_-222325?style=flat-square&labelColor=222325) | `#FFFFFF` ![](https://img.shields.io/badge/_-FFFFFF?style=flat-square&labelColor=FFFFFF) |
| Hover / input (`--secondary`, `--muted`, `--input`) | `#27282B` ![](https://img.shields.io/badge/_-27282B?style=flat-square&labelColor=27282B) | `#F5F5F5` ![](https://img.shields.io/badge/_-F5F5F5?style=flat-square&labelColor=F5F5F5) |
| Raised (`--surface-raised`) | `#2E3033` ![](https://img.shields.io/badge/_-2E3033?style=flat-square&labelColor=2E3033) | `#EDEDED` ![](https://img.shields.io/badge/_-EDEDED?style=flat-square&labelColor=EDEDED) |
| Hairline (`--border`) | `#292B2E` ![](https://img.shields.io/badge/_-292B2E?style=flat-square&labelColor=292B2E) | `#DBDBDB` ![](https://img.shields.io/badge/_-DBDBDB?style=flat-square&labelColor=DBDBDB) |
| Strong rim (`--border-strong`) | `#383A3E` ![](https://img.shields.io/badge/_-383A3E?style=flat-square&labelColor=383A3E) | `#BDBDBD` ![](https://img.shields.io/badge/_-BDBDBD?style=flat-square&labelColor=BDBDBD) |
| Foreground (`--foreground`) | `#EEF0F2` ![](https://img.shields.io/badge/_-EEF0F2?style=flat-square&labelColor=EEF0F2) | `#171717` ![](https://img.shields.io/badge/_-171717?style=flat-square&labelColor=171717) |
| Secondary ink (`--foreground-secondary`) | `#C5C9CE` ![](https://img.shields.io/badge/_-C5C9CE?style=flat-square&labelColor=C5C9CE) | `#424242` ![](https://img.shields.io/badge/_-424242?style=flat-square&labelColor=424242) |
| Muted ink (`--muted-foreground`) | `#ADB2B8` ![](https://img.shields.io/badge/_-ADB2B8?style=flat-square&labelColor=ADB2B8) | `#545454` ![](https://img.shields.io/badge/_-545454?style=flat-square&labelColor=545454) |
| Faint ink (`--foreground-faint`) | `#888E96` ![](https://img.shields.io/badge/_-888E96?style=flat-square&labelColor=888E96) | `#6B6B6B` ![](https://img.shields.io/badge/_-6B6B6B?style=flat-square&labelColor=6B6B6B) |
| Primary fill (`--primary`) | `#F3F5F6` ![](https://img.shields.io/badge/_-F3F5F6?style=flat-square&labelColor=F3F5F6) | `#171717` ![](https://img.shields.io/badge/_-171717?style=flat-square&labelColor=171717) |
| Accent (`--accent`) | `#3D8BFF` ![](https://img.shields.io/badge/_-3D8BFF?style=flat-square&labelColor=3D8BFF) | `#096CDC` ![](https://img.shields.io/badge/_-096CDC?style=flat-square&labelColor=096CDC) |
| Success (`--success`) | `#22C35E` ![](https://img.shields.io/badge/_-22C35E?style=flat-square&labelColor=22C35E) | `#15803D` ![](https://img.shields.io/badge/_-15803D?style=flat-square&labelColor=15803D) |
| Warning (`--warning`) | `#F59E0B` ![](https://img.shields.io/badge/_-F59E0B?style=flat-square&labelColor=F59E0B) | `#A95C04` ![](https://img.shields.io/badge/_-A95C04?style=flat-square&labelColor=A95C04) |
| Destructive (`--destructive`) | `#DF3A3A` ![](https://img.shields.io/badge/_-DF3A3A?style=flat-square&labelColor=DF3A3A) | `#C52020` ![](https://img.shields.io/badge/_-C52020?style=flat-square&labelColor=C52020) |

These are the tokens from the desktop app
(`dodaios/ui/web/frontend/src/index.css`), as hex. `dodaios/ui/theme.py`
(`WINDOW_BACKGROUND`), the boot splash tokens in `frontend/index.html` (`--jbs-*`), the
README, and any brand asset must stay on the same values so nothing drifts. Today
`theme.py` and the splash still paint the earlier dark canvas, `#0A0A0A`.

### Rules

- **Neutral, both modes.** Light surfaces, rims and ink carry zero saturation. Dark is a
  cool charcoal room (`#161718`) with lighter objects on it; light is the same ladder
  inverted on white. No warm cast, no cream.
- **One accent.** Blue (`#3D8BFF` dark / `#096CDC` light) is the only hue that means
  "interactive or selected": links, focus rings, the active nav row's bar, selected rows
  (`--accent` at 12 % as the wash), progress bars, informational callouts. It never fills a
  primary button — that stays white on dark and black on light.
- **Status colours are for status.** Green for live dots and "running", amber for paused or
  quota, red for failed and destructive actions. Provider logos keep their real colours,
  the sixteen ANSI slots stay coloured, diffs stay green/red.
- **Elevation by surface, not shadow.** Shadows exist only on popovers, dialogs and the
  composer. No glows.
- **Dark surfaces are derived, not picked.** Every dark surface and rim is the room's
  lightness (`--theme-base`, 9) plus a number of steps of `--theme-contrast` (1), so
  the ladder above moves as one. Motion (`--motion-*`, 150–300 ms, exits faster) and
  the reading column (`--reading-column` 720 px, `--reading-size` 15 px,
  `--reading-leading` 1.7) are variables too; reduced motion and reduced transparency
  are honoured app-wide.
- **Both modes, always.** A colour comes from a theme token or from the per-appearance
  tables in `terminalThemes.ts`. Never hardcode one mode's value.
- **The logo** is the hooded figure in black and white: black ink on a white tile, white ink
  on dark surfaces. It is the primary Dodaios logo; no other mark stands in for it. Its single source is `assets/brand/dodaios-logo.svg`; every icon is
  rendered from it by `scripts/make_app_icon.py`. App icons (taskbar, tray, dock, launcher)
  show the head and shoulders, so the face stays readable at 16-48 px; logo surfaces (boot
  splash, orb mascot, social card) show the whole figure.
- **Rasters convert on max(r, g, b), the orb on luma.** That is what keeps a mark legible
  after it loses its colour.

## Typography

One family. Six sizes. Three weights.

| Use | Typeface | Notes |
|---|---|---|
| Interface and display | **Inter Variable** | 400 body, 500 labels / nav / buttons, 600 titles. Display text is the same family with `-0.02em` tracking. No 700 in UI text. |
| Code / mono / tagline | **JetBrains Mono** (500) | Letter-spaced caps for taglines and labels |

| Step | Size / line | Use |
|---|---|---|
| `text-xs` | 12 / 16 | badges, keyboard hints, table meta — the only 12 px |
| `text-sm` | 13 / 18 | dense table cells, chip labels, code |
| `text-base` | 14 / 20 | body, sidebar items, inputs, buttons |
| `text-lg` | 16 / 24 | card and list titles, composer text |
| `text-xl` | 20 / 28 | view titles |
| `text-2xl` | 28 / 34 | home greeting only |

Spacing sits on a 4 px grid. Radii: 4 px badges, 8 px buttons / inputs / chips / menu
items, 12 px cards / panels / dialogs, 16 px only the composer and hero cards, full only
avatars and status dots. No pill-shaped buttons or chips.

Both families ship inside the app bundle (`@fontsource` packages, SIL OFL 1.1); nothing is
fetched from a remote host.

## The wordmark

The wordmark is the word **DODAIOS** as an embossed, beveled **metallic-gold** wordmark
on matte black — chunky geometric capitals with 3D bevels, specular highlights, a warm
golden bloom, and faint embers. It should read like forged gold, not flat text.

- **Live banner:** [`../assets/brand/banner.png`](../assets/brand/banner.png) — the
  gold mascot next to the pixel wordmark DODAIOS, 2172×724 (3:1).
- **Source:** [`../assets/brand/banner.html`](../assets/brand/banner.html) renders it:
  `pwsh assets/brand/render.ps1 -In banner.html -Out banner.png -W 1086 -H 362 -Scale 2`.

### Do

- Keep clear space around the wordmark of at least the cap-height on every side.
- Keep it on a dark, low-detail background so the glow reads.
- Keep the distress subtle — legibility first.

### Don't

- Don't recolor it (no blue, no white-only, no rainbow).
- Don't crank the glitch until letters are hard to read — it's seasoning, not the dish.
- Don't place it on a busy photo without a dark scrim behind it.
- Don't stretch, condense, or rotate it.

## Voice & tone

Write like a senior engineer who respects the reader's time.

- **Honest over hype.** State what's live, what's pending, and what's unverified — the way
  the product's own verification badges do. No "blazingly fast", no exclamation storms.
- **Concrete over abstract.** Show the mechanism, not the marketing.
- **Sparing with emoji.** A single functional marker is fine; a wall of them is not.
- **English for artifacts** (code, docs, commits); the assistant *speaks* de/en/es/pt/fr at
  runtime, but everything written into the repo is English.

## Asset index

| Asset | Path |
|---|---|
| Hero banner (live) | `assets/brand/banner.png` |
| Hero banner (source) | `assets/brand/banner.html` → `banner.png` |
| Banner render script | `assets/brand/render.ps1` |
| Logo (vector source) | `assets/brand/dodaios-logo.svg` |
| Logo (raster master, 1254 px) | `assets/brand/dodaios-logo.png` |
| App icon (rendered) | `assets/icons/dodaios.ico`, `dodaios-1024.png`, `dodaios.icns` |
| App screenshots (README) | `assets/readme/` |
