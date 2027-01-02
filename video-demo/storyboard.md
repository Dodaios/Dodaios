# Dodaios Official Demo & Tutorial Video — Production Script & Storyboard

- **Target Artifact:** `video-demo/storyboard.md` (Phase 2 Deliverable — User Approval Gate before Phase 3 TTS & Phase 4 Capture/Render)
- **Product Audited Against:** `dodaios 6.0.1` (`main`), Apache-2.0, Windows / macOS / Linux desktop app & headless server
- **Total Runtime:** `06:25` (`385 seconds`) across `6 Chapters` and `24 Scenes` (`23` spoken TTS segments + `1` 2-second Signal Gold logo sting)
- **Total Spoken Volume:** `1,123 words` across `101 sentences` — **`175.0 WPM` overall** (`175.9 WPM` across `383s` spoken; `194.2 WPM` kinetic hook; `168.0–177.6 WPM` grounded live workflows; `177.3 WPM` quick tour; `154.7 WPM` CTA & dry-humor coda)
- **API Spend Policy:** **\$0.00 paid LLM API spend** in Phase 4 capture (100% deterministic seeded SQLite stores, offline git fixtures, `tests/fakes/`, and genuine zero-API-call `dodaios.rsi.*` runs)

---

## 1. Production Blueprint & Technical Specs

### 1.1 Pacing & Rhetorical Architecture
The demo follows a deliberate **barbell energy profile** derived from our reference demo blueprint:
- **Kinetic Hook (`00:00–01:20`, `80s`, `194.2 WPM`):** Fast `2.5s` average visual cuts (`1.8s` visual beats), zero-filler cold open straight onto the live workspace and thesis question, rapid 5-pillar capability cards, and clean local-contract architecture badges — brisk enough to hold attention while staying comfortably within Gemini TTS's articulate range on dense technical terms.
- **Grounded Live Proof (`01:20–04:55`, `215s`, `171.6 WPM` avg):** Deliberately slows to `5.0–6.7s` cuts (with a near-continuous single-take feel on Workflow 1) so engineers can actually read diffs, tool streams, SQLite rows, benchmark tables, and live node editors without motion fatigue.
- **Quick-Tour Compression (`04:55–05:40`, `45s`, `177.3 WPM`):** Tightens to `3.5–4.5s` cuts across three asymmetric 60/40 capability cards (`15s` each).
- **Kinetic CTA Snap-Back & Dry-Humor Coda (`05:40–06:25`, `45s`, `154.7 WPM`):** Snaps back to crisp `2.5s` visual beats (`3.5–4.5s` terminal install cuts at `1.90x` zoom), closes with a 12-second deadpan developer coda paying off Workflow 1's verification rule, and exits on a clean 2-second Signal Gold logo sting.
- **Spoken Cadence:** `101` sentences, average `11.1` words, median `11` words, `40%` punchy short sentences (`≤8` words) mixed with concise `12–18` word technical explanations so Gemini TTS reads naturally with crisp developer authority.

### 1.2 Master Video & Framing Specifications

| Parameter | Specification |
|---|---|
| **Canvas Resolution & Aspect** | `1920x1080` (`16:9`) master |
| **Frame Rate** | `60.000 fps` timeline (Playwright captures at `1920x1080`; `device_scale_factor=2` on zoomed `1.50x–1.90x` close-ups for tack-sharp typography) |
| **Delivery Codec** | H.264 (`libx264`, `-profile:v high`, `-pix_fmt yuv420p`, `-crf 17`, `-movflags +faststart`) |
| **Chrome-Free Viewport Framing** | Pure `16:9` app viewport — **zero** browser URL bar, tabs, bookmarks, OS menu bar, or dock. Full-app (`1.00x`) captures sit inside a `12px`-radius rounded bezel with `12px` matte dark backdrop margin and `0 20px 60px rgba(0,0,0,0.45)` drop shadow |
| **Synthetic Pointer** | Smooth cubic-Bezier interpolated pointer (`28–32px` crisp high-contrast arrow) with subtle `180ms` `#3D8BFF` click ripple ring |

### 1.3 Dodaios Visual Identity Tokens (100% Native to Codebase)
All motion graphics, title cards, badges, lower thirds, and callouts use Dodaios's verified design system tokens rather than any third-party template palette:

| Token / Asset | Exact Value | Production Role |
|---|---|---|
| **Brand Mark** | `assets/brand/dodaios-logo.svg` (`viewBox="0 0 256 256"`, single even-odd hooded silhouette) | Hero constellation center, `SpeedBadge` emblem, closing 2s logo sting |
| **Stage / App Ground (`--background`)** | `#0A0A0A` (`#000000` on closing sting) | Full-bleed dark room canvas and terminal backdrop |
| **Sidebar Rail (`--sidebar`)** | `#0F0F0F` | Standing navigation chrome |
| **Card / Panel Surface (`--card`)** | `#171717` (`--popover`: `#1C1C1C`, `--secondary`: `#1F1F1F`) | Capability cards, floating bezels, proof sheets, `TourCard` panels |
| **Hairline Border (`--border`)** | `#262626` (`--border-strong`: `#383838`) | Bezel rims, `CodePill` frames, table rules |
| **Primary Text (`--foreground`)** | `#FAFAFA` (`--foreground-strong`: `#FFFFFF`, secondary `#C2C2C2`, muted `#ABABAB`) | Headings, captions, bullet copy, numeric readouts |
| **In-App Signal Blue (`--accent`)** | `#3D8BFF` | Interactive focus rings, click ripples, UI callout borders, `ChapterTag` index |
| **Dodaios Signal Gold (Hero Accent)** | `#FFD60A` (gradient `#FFF07A` 0% -> `#FFD60A` 55% -> `#B8860B` 100%; ambient glow `rgba(255, 214, 10, 0.10)`) | Hero cards, `HighlightBar` sweeps on key proofs, terminal prompt chevron, closing logo sting |
| **Semantic Status Tokens** | `--success` `#22C35E` · `--warning` `#F59E0B` · `--destructive` `#DF3A3A` · `--gh-merged` `#A371F7` | Verification pass/fail chips, BETA/Preview badges, CI status, merged PR tags |
| **Node Type Accents (Dark Mode)** | Docs `hsl(214 92% 70%)` · Slides `hsl(26 92% 66%)` · Sheets `hsl(140 50% 57%)` · Analytics `hsl(352 88% 72%)` · Whiteboard `hsl(322 78% 73%)` · Clips `hsl(182 60% 54%)` | Workflow 3 library card accents and node-type micro-labels |
| **Typography (All Bundled Offline)** | **Pixelify Sans Bold** (`700`, `6px` tracking) for `DODAIOS` wordmark · **Inter Variable SemiBold** (`600`, `-0.02em` tracking) for headings & UI · **JetBrains Mono** (`400/600/700`) for terminal, `CodePill`, and `ChapterTag` | Matches `assets/brand/banner.html` and frontend `@fontsource` bundles |

### 1.4 Camera Zoom, Motion & Overlay Grammar

| Component / Motion | Exact Specification | Usage Rule |
|---|---|---|
| **Full Context (`1.00x`)** | Hold `4–8s` inside `12px` rounded bezel | Re-establishes spatial layout at workflow entry/exit and every `10–15s` |
| **Zoom Tier 1 — Reading / Metric (`1.35x`)** | `450ms` in / `400ms` out, `cubic-bezier(0.22, 1, 0.36, 1)` | Memory cards, self-improvement score curve, Analytics dashboards, diff summaries |
| **Zoom Tier 2 — Split-Pane / Context (`1.50x`)** | `450ms` in / `400ms` out, `cubic-bezier(0.22, 1, 0.36, 1)` | Dual coding threads + terminal drawer, Team Room canvas + exchanges, NodeBar pin comments |
| **Zoom Tier 3 — Composer / Terminal (`1.85x–1.95x`)** | `500ms` in / `400ms` out, `cubic-bezier(0.22, 1, 0.36, 1)` | Prompt typing, `dodaios.rsi.*` terminal invocations, Chapter 6 one-line installers (phone-legible) |
| **Diegetic UI-Anchor Reset + `ChapterTag`** | `0.8s` clean cut onto the workflow's real UI view + non-blocking top-left pill (`x: 40px, y: 36px`, `#171717`/85% glass, `1px solid #262626`, `15px` uppercase tracked JetBrains Mono, visible `2.2s`) | Zero momentum-killing 3-second corporate chapter slides |
| **Signature Time-Ramp Pill (`SpeedBadge`)** | Bottom-left (`x: 40px, y: 970px`), `height: 56px`, `border-radius: 14px`, `#171717` card with `1.5px` `#FFD60A` rim, Dodaios emblem + `⏩ x3` or `⏩ x8` (`26px` bold Inter); spring-scales in (`200ms`), flips to `▶ 1x` (`350ms`), fades out (`200ms`) | Proves live multi-step execution is real and un-faked (`scene_07` at `⏩ x3`, `scene_12` at `⏩ x8`) |
| **Translucent Highlighter Sweep (`HighlightBar`)** | Bounding box over exact UI/terminal text (`padding: 4px 8px`, `border-radius: 4px`), `#FFD60A` at `0.28` opacity (or `#3D8BFF` at `0.30` on CTA actions); sweeps left-to-right via `clip-path` over `350ms` (`cubic-bezier(0.16, 1, 0.3, 1)`), holds `1.8s`, fades `250ms` | Draws the eye cleanly without cheesy red arrows or circles |
| **Architecture Pills (`CodePill`)** | `22px` bold JetBrains Mono, `#171717` fill, `1.5px` `#3D8BFF` or `#FFD60A` border, `border-radius: 8px`, `180ms` pop-in staggered by `120ms` | Chapter 1 architecture diagram and Workflow 1 verification rule callouts |
| **Asymmetric 60/40 Tour Card (`TourCard`)** | `#0A0A0A` canvas, centered `44px` Inter SemiBold title (`y: 52px`), left `65%` live rounded clip (`x: 48px, y: 140px, w: 1180px, h: 790px`, `16px` radius), right `35%` (`x: 1272px, w: 600px`) 4 concise bullets (`24px`, **bold 2–3 word verb lead-ins**) revealed progressively synced to VO | Chapter 5 Quick Tour (`scene_18`, `scene_19`, `scene_20`) |
| **Cuts & Transitions** | `85%+` instant hard cuts (`0ms`); `220–260ms` subtle vertical fade-slide (`16px`) only between Hook capability cards and `TourCard` slides | Crisp engineering cadence, never sluggish slide-deck dissolves |

### 1.5 Broadcast Audio Mix & Loudness Specification

| Audio Parameter | Target Specification | Implementation / FFmpeg Reference |
|---|---|---|
| **Master Loudness & Ceiling** | **`-14.0 LUFS`** integrated, **`-1.1 dBFS`** (`-1.0 dBTP`) brickwall true peak, `LRA ≤ 7 LU` | Two-pass `loudnorm=I=-14:TP=-1.0:LRA=7` on final mux |
| **Voiceover Dialogue Stem** | Speech RMS **`-17.0 dBFS`** (`-16` to `-18 dBFS` band), `80 Hz` high-pass filter, gentle `2.5:1` vocal compression, mono centered | Gemini TTS WAV stems (`24 kHz` or `48 kHz` PCM upsampled cleanly to `48 kHz` stereo timeline) |
| **Continuous Underscore Bed** | Minimalist dark electronic / subtle rhythmic pulse running **100% end-to-end with zero dead air** (`0.0s` below `-55 dBFS`); sits at **`-28 to -30 dBFS`** under active speech (**`-9 to -15 dB` ducking**) | FFmpeg `sidechaincompress=threshold=0.03:ratio=5:attack=80:release=420:makeup=1` keyed by VO stem |
| **Intentional Music Swells** | Swells **`+6 to +10 dB`** (up to `-19 dBFS`) only on chapter boundary anchors (`0.6–0.9s`), coda beat (`0.6s`), and closing 2s sting | Keyframed volume automation at `01:20`, `02:35`, `03:50`, `04:55`, `05:40`, `06:23` |
| **Inter-Sentence Pacing Trim** | `0.18–0.30s` intra-scene breath gaps; **zero** accidental pauses `≥0.80s` during walkthroughs | Silence trimming on raw TTS segments prior to timeline placement |
| **Subtle UI SFX** | Restrained mechanical keystroke ticks (`-26 dBFS`), soft pointer clicks (`-24 dBFS`), faint speed-ramp hum (`-27 dBFS`), and one dry red-alert chime on the `scene_23` coda (`-22 dBFS`) | Never spam whooshes or sub-drops |

### 1.6 Editorial & Policy Guardrails (Verified Compliant)
- **Zero competitor brand names** anywhere in spoken narration, on-screen copy, tables, or production notes (`AGENTS.md`, `scripts/ci/check_design_references.py`). Coding-agent runners are described strictly by the shared multi-runner / ACP JSON-RPC 2.0 capability contract (`10 built-in coding-agent CLIs + custom CLIs + ACP runtimes`, `11 model provider families`).
- **Zero retired features:** No Knowledge Wiki / Obsidian vault, no Awareness window watcher, no named Society agents (`?view=agents`), no Mission Deck front page, and no removed 7th `design` node type.
- **Zero trademarked legacy names** in spoken script, on-screen UI text, or visual overlays.
- **Zero AI hype or clichés:** No banned buzzwords, no synthetic filler openings, present tense describing what `main` actually does today (`docs/positioning.md`).
- **Mandatory honest caveats preserved cleanly in context (`docs/positioning-claims.md`):**
  1. Plans & keys: launches each coding agent's official CLI; user signs in themselves or uses own keys / local models; no Dodaios account, no paid tier, no markup (`scene_02`, `scene_05`).
  2. Local vs. network: local files on disk; request payloads go to selected models/services plus the project's small OAuth token service for Google, Slack, or Figma sign-ins (`scene_04`).
  3. Coding verification scope: only orders given by the lead assistant to a coding agent receive a verification verdict (`scene_09`).
  4. Self-improvement scope: exact qualified "first" claim (`scene_11`); no model fine-tuning or source-code self-editing; runs while away on subscriptions/local models (`scene_12`).
  5. Nodes scope: plain-English names before "nodes" (`scene_14`); column formulas rather than cell formulas; no Word, PowerPoint, or Excel import/export (`scene_15`).
  6. Permissions & maturity: Bypass permissions default vs. asking-mode hard limits (`scene_19`); 2 of 48 plugins live-proven & rest badged Preview, Factory badged BETA (`scene_20`); Windows 11 live desktop sign-off vs. macOS/Linux test-covered builds (`scene_22`).
  7. Terminology discipline: never refer to the assistant as an "agent" in the same sentence as "coding agent".

---

## 2. Chapter-by-Chapter & Scene-by-Scene Script and Storyboard

### YouTube Chapter Markers
- `0:00` Dodaios Explained in 80 Seconds
- `1:20` Workflow 1: Multi-Runner Agentic IDE, Team Threads & Verification
- `2:35` Workflow 2: SQLite Memory Vault & Measured Self-Improvement
- `3:50` Workflow 3: Nodes — Native Docs, Slides, Sheets, Analytics, Whiteboard & Clips
- `4:55` Quick Tour: Tiling, Folio, Trust, Voice Hub, Extensions & Factory (Beta)
- `5:40` Getting Started in One Line

---

### Chapter 1 (`00:00–01:20`, `80s` | `259 words` | `194.2 WPM` | Avg Shot: `2.5s`)
*Hook — Dodaios Explained in 80 Seconds*

#### `scene_01` — Cold Open & Copy-Paste Glue Pain
- **Audio File:** `scene_01.wav`
- **Timestamp:** `00:00–00:15` | **Duration:** `15s` | **Word Count:** `49 words` | **Target WPM:** `196.0 WPM`
- **Voiceover (Spoken Verbatim):**
  > How much of your day goes to being the copy-paste glue between AI tools? Chat lives in one window. Dictation in another. Docs and slide decks somewhere else. And every coding agent sits in its own terminal, blind to what the others did. It is slow, noisy, and fragile.
- **On-Screen Visual Actions:**
  - `00:00–00:04` (`1.00x`, rounded bezel): Cold open straight onto live Dodaios dark workspace (`http://127.0.0.1:47990/?view=chats`, `[data-testid="home-view"]`) for 1.8s, then instant cut (`0ms`) to minimalist matte-black (`#0A0A0A`) motion graphic header: `TOOLS I OPEN JUST TO SHIP ONE PR` (Inter SemiBold `#FAFAFA`).
  - `00:04–00:12` (5 rapid `1.6s` visual hits): Chaotic overlapping dark-mode mock panes pile onto the canvas — a generic chat box, a floating dictation widget, a detached slide deck, and four separate terminal windows stacked unevenly — visually burying the title card.
  - `00:12–00:15` (hard punch cut): All overlapping panes snap-collapse inward into a single clean `#171717` window outline bordered in `#FFD60A`, stripping the header down to `ONE WORKSPACE FOR ALL OF THEM`.
- **Audio / Music / SFX Cue:** Crisp upbeat dark-electronic underscore enters cleanly at `00:00.0` (`-28 dBFS` under VO); 4 soft dry window-pop ticks (`-25 dBFS`) synced to the stacking panes; crisp tactile snap (`-23 dBFS`) as panes collapse at `00:12.5`. Zero dead air.
- **Transition Out:** Hard cut (`0ms`) into live Dodaios desktop app.
- **Deterministic Capture & Seed Requirement:** Pure HTML/CSS motion-graphic capture via Playwright (`1920x1080`, 60fps) + static cold-open frame from seeded `?view=chats` instance (zero API calls).

#### `scene_02` — Definition First: What Dodaios Is
- **Audio File:** `scene_02.wav`
- **Timestamp:** `00:15–00:31` | **Duration:** `16s` | **Word Count:** `52 words` | **Target WPM:** `195.0 WPM`
- **Voiceover (Spoken Verbatim):**
  > Dodaios is the open-source desktop app with a voice-controlled, self-improving AI agent. It installs locally on Windows, macOS, and Linux, or runs headless on a server. One assistant directs the coding agents and models you already pay for. Which models? Whichever ones you want. No Dodaios account. No paid tier. No markup.
- **On-Screen Visual Actions:**
  - `00:15–00:19` (`1.00x`, rounded bezel): Live Dodaios desktop shell (`?view=chats`, `[data-testid="sidebar"]`, `[data-testid="home-conversation-column"]`). Subtle bottom-center lower-third (`#171717` pill, `#FFD60A` dot): `Dodaios 6.0.1 · Apache-2.0 · Local Desktop & Headless Server`.
  - `00:19–00:23` (`1.35x` push-in on `[data-testid="sidebar-rail"]` + voice/chat input bar): Quick OS capability chips flash cleanly at bottom right (`Windows` · `macOS` · `Linux` · `dodaios serve`).
  - `00:23–00:27` (hard cut, `1.45x`): Opens Settings Hub -> API Keys / Providers view (`?view=apikeys`) showing multi-provider family rows + local Ollama option (zero live secrets displayed).
  - `00:27–00:31` (3 fast `1.3s` kinetic text-over-dark cuts synced to the three short punches): `NO DODAIOS ACCOUNT` -> `NO PAID TIER` -> `NO MARKUP` (Inter SemiBold `#FAFAFA` with `#FFD60A` `HighlightBar` sweep across `NO MARKUP`).
- **Audio / Music / SFX Cue:** Music bed steady at `-28 dBFS`; three crisp low-level hi-hat/click accents (`-25 dBFS`) synced to `No Dodaios account. No paid tier. No markup.`
- **Transition Out:** `220ms` vertical slide-fade (`16px`) into capability cards.
- **Deterministic Capture & Seed Requirement:** Seeded local headless instance (`?view=chats`, `?view=apikeys`) with `PYTHON_KEYRING_BACKEND=keyring.backends.fail.Keyring` (no real keys present or exposed).

#### `scene_03` — Rapid 5-Pillar Capability Montage
- **Audio File:** `scene_03.wav`
- **Timestamp:** `00:31–00:53` | **Duration:** `22s` | **Word Count:** `73 words` | **Target WPM:** `199.1 WPM`
- **Voiceover (Spoken Verbatim):**
  > Five pillars share one dark, keyboard-first workspace where context carries across tasks. First: an Agentic IDE running up to four coding threads side by side, plus multi-model teams and SSH to your own servers. Second: independent diff and CI verification on delegated runs. Third: a readable SQLite memory vault shared by voice and chat. Fourth: measured self-improvement under a fixed judge kernel. Fifth: native editors for docs, decks, sheets, dashboards, whiteboards, and clips.
- **On-Screen Visual Actions:**
  - `00:31–00:34` (`1.00x`): Full matte-black workspace pan (`?view=chats` showing unified sidebar `[data-testid="sidebar-list"]`).
  - `00:34–00:53` (5 crisp capability cards, `~3.8s` each, `#171717` rounded bezel over `#0A0A0A` ground with top-left `#FFD60A` numeric pill `01`–`05` + real live UI clip inside each card):
    1. `00:34–00:38` — `01 · AGENTIC IDE`: `?view=agentic-ide` (`[data-testid="igentic-ide"]`) showing 3 side-by-side columns + Team Room badge + SSH `Computers` tag.
    2. `00:38–00:41.5` — `02 · RUN VERIFICATION`: Clean terminal card of `python -m dodaios.rsi.report` with green `ci ok` and `violations` columns highlighted.
    3. `00:41.5–00:45` — `03 · MEMORY VAULT`: `?view=memory` (`[data-testid="memory-vault-view"]`) showing `data/memory/vault.db` cards and FTS5 search bar.
    4. `00:45–00:49` — `04 · SELF-IMPROVEMENT`: `?view=self-improvement` (`[data-testid="self-improvement-view"]`) showing score curve and proof sheet.
    5. `00:49–00:53` — `05 · NATIVE NODES`: `?view=visualization` (`[data-testid="visualization-stage"]`) showing all 6 color-coded node cards (`Docs`, `Slides`, `Sheets`, `Analytics`, `Whiteboard`, `Clips`).
- **Audio / Music / SFX Cue:** Music bed holds `-28 dBFS` with subtle rhythmic pulse; crisp soft card-tick (`-25 dBFS`) on each `01`–`05` pillar reveal.
- **Transition Out:** Hard cut (`0ms`) to architecture diagram canvas.
- **Deterministic Capture & Seed Requirement:** Real captured screenshots/short clips from the seeded demo instance across all 5 views + real read-only `python -m dodaios.rsi.report` output (zero API calls).

#### `scene_04` — Under-the-Hood Architecture & Local-First Honesty
- **Audio File:** `scene_04.wav`
- **Timestamp:** `00:53–01:10` | **Duration:** `17s` | **Word Count:** `56 words` | **Target WPM:** `197.6 WPM`
- **Voiceover (Spoken Verbatim):**
  > Under the hood sits one open local contract. Ten built-in coding-agent CLIs, custom CLIs, Agent Client Protocol runtimes, and eleven model provider families, including local Ollama. Chats, memory, nodes, settings, and tuning stay as local files. Only request data reaches your chosen model or service, plus a small OAuth service for Google, Slack, or Figma sign-ins.
- **On-Screen Visual Actions:**
  - `00:53–01:01` (`#0A0A0A` architectural diagram): Clean layered block diagram showing the local runtime (`FastAPI + React SPA` -> `Lead Orchestrator` -> `Shared Runner & ACP Contract` -> `Local SQLite Stores`).
  - Staggered `CodePill` pop-ins (`180ms` scale, `120ms` stagger, `#3D8BFF` rim): `10 Built-in CLIs`, `Custom CLIs`, `ACP JSON-RPC 2.0`, `11 Provider Families`, `Ollama (Local)`, `MCP`.
  - `01:01–01:06` (local file persistence cluster lights up in `#FFD60A` rim `CodePill`s): `vault.db`, `agent_chat.db`, `verification.db`, `bench.db`, `dodaios.toml`, `get_secret()`.
  - `01:06–01:10` (subtle dotted outbound arrow to clean neutral right-hand node): `Request payload -> Selected Model / Service` + compact footnote badge `OAuth token service: Google · Slack · Figma sign-ins only`.
- **Audio / Music / SFX Cue:** Music steady at `-28 dBFS`; gentle micro-ticks (`-27 dBFS`) on staggered `CodePill` pop-ins.
- **Transition Out:** `220ms` cross-dissolve into radial constellation.
- **Deterministic Capture & Seed Requirement:** Pure deterministic HTML/SVG motion graphic rendered via headless Chromium/Playwright at `1920x1080` / 60fps.

#### `scene_05` — Radial Constellation & Proof Bridge
- **Audio File:** `scene_05.wav`
- **Timestamp:** `01:10–01:20` | **Duration:** `10s` | **Word Count:** `29 words` | **Target WPM:** `174.0 WPM`
- **Voiceover (Spoken Verbatim):**
  > Dodaios starts each coding agent's official CLI, and you sign in yourself. No walled garden. No vendor lock-in. Let me show you how it works in three real workflows.
- **On-Screen Visual Actions:**
  - `01:10–01:16` (`#0A0A0A` radial constellation): Official hooded mark (`assets/brand/dodaios-logo.svg` in `#FFD60A` with soft `rgba(255, 214, 10, 0.10)` halo) at center. Eight crisp `#262626` -> `#3D8BFF` glowing spokes converge inward from labeled nodes: `Voice`, `Agentic IDE`, `Team Threads`, `Verification`, `Memory Vault`, `Self-Improvement`, `Nodes`, `Trust`.
  - `01:16–01:19`: Spokes pulse once into center mark; bottom caption pill reads `Official CLIs · Your Sign-In · Local Workspace`.
  - `01:19–01:20`: Smooth `0.8s` zoom-fade out of center mark directly into the live Lead Assistant window (`189.1 WPM` active over the `9.2s` spoken lead-in so the `0.8s` music swell breathes cleanly).
- **Audio / Music / SFX Cue:** Music bed swells cleanly by `+7 dB` (`-28 dBFS` -> `-21 dBFS`) across `01:19.2–01:20.0` as the hook hands off to Workflow 1.
- **Transition Out:** Diegetic UI-anchor reset (`800ms`) onto `?view=chats`.
- **Deterministic Capture & Seed Requirement:** Deterministic HTML/SVG animation rendered via Playwright using the real `assets/brand/dodaios-logo.svg` path.

---

### Chapter 2 (`01:20–02:35`, `75s` | `210 words` | `168.0 WPM` | Avg Shot: `5.8s` + Continuous Single-Take Proof)
*Workflow 1 — Multi-Runner Agentic IDE, Team Threads & Independent Run Verification*

#### `scene_06` — Diegetic Anchor Reset & Lead-to-IDE Handoff
- **Audio File:** `scene_06.wav`
- **Timestamp:** `01:20–01:36` | **Duration:** `16s` | **Word Count:** `47 words` | **Target WPM:** `176.2 WPM`
- **Voiceover (Spoken Verbatim):**
  > Start with code. Instead of re-explaining a repository across four terminals, you speak or type one goal to the lead assistant. Here, we ask it to fix a VAT rounding bug in a local invoicing library, add regression tests, and open the work in the Agentic IDE.
- **On-Screen Visual Actions:**
  - `01:20–01:22.2` (`1.00x`, rounded bezel): Diegetic UI-anchor reset onto `?view=chats` (`[data-testid="home-view"]`). Non-blocking top-left `ChapterTag` fades in for `2.2s`: `01 · AGENTIC IDE & VERIFICATION`.
  - `01:22.2–01:29` (`1.85x` smooth zoom onto composer inside `[data-testid="home-conversation-column"]`): Synthetic pointer focuses composer; types crisp request: `Fix the half-up VAT rounding bug in ledger/invoice.py, add pytest regression tests, and hand off to a worktree thread.`
  - `01:29–01:36` (`1.35x` pull-back): Lead assistant responds cleanly with a codebase-grounded coding brief card linking straight to the `ledger` project thread; synthetic pointer clicks the Agentic IDE project entry in `[data-testid="sidebar-list"]` to switch directly to `?view=agentic-ide`.
- **Audio / Music / SFX Cue:** Music ducks back smoothly from `-21 dBFS` to `-29 dBFS` at `01:20.2`; subtle mechanical keystroke ticks (`-26 dBFS`) while typing; soft click tick (`-24 dBFS`) on sidebar transition.
- **Transition Out:** Continuous in-app navigation (no hard cut — single-take continuity into `scene_07`).
- **Deterministic Capture & Seed Requirement:** Seeded `ledger` offline Git repo (from `scripts/readme_demo/demo-instance.sh`, containing `ledger/invoice.py` and `ledger/money.py`) + deterministic streaming reply via local `tests/fakes/fake_openai_server.py` hooked to keyless `local-openai` provider (or pre-seeded conversation + typed replay; zero external network calls).

#### `scene_07` — Multi-Runner Side-by-Side Columns & `⏩ x3` Live Stream
- **Audio File:** `scene_07.wav`
- **Timestamp:** `01:36–01:55` | **Duration:** `19s` | **Word Count:** `55 words` | **Target WPM:** `173.7 WPM`
- **Voiceover (Spoken Verbatim):**
  > One click over, the Agentic IDE runs up to four coding threads side by side in isolated Git worktrees. Every supported CLI and Agent Client Protocol runtime maps to the same tool stream, diff viewer, and terminal drawer. Let's speed this run up three times so you can watch real tool calls and tests land.
- **On-Screen Visual Actions:**
  - `01:36–01:41` (`1.00x`, continuous take): `?view=agentic-ide` (`[data-testid="igentic-ide"]`) showing 3 side-by-side thread columns (highlighting the `MAX_THREAD_COLUMNS = 4` multi-column workspace) labeled by runner capability/worktree (`CLI Runner A · wt/vat-fix`, `ACP Runtime · wt/cli-export`, `Custom CLI · wt/docs-lint` — zero competitor product names!).
  - `01:41–01:47` (`1.50x` smooth pan/zoom onto left two columns + open Git diff pane & bottom terminal drawer): Tool-call cards (`Read`, `Edit`, `Bash`), reasoning strip, and plan checklist render identically across both the CLI runner and the ACP JSON-RPC 2.0 column.
  - `01:47–01:53` (time-ramped real capture): Bottom-left `SpeedBadge` springs in displaying **`⏩ x3`** (`#171717` card, `#FFD60A` rim, Dodaios emblem) as the `ledger` thread streams its `Edit` diff in `ledger/invoice.py` (`to_cents(self.net * self.vat_rate)`, using `to_cents` / `ROUND_HALF_UP` from `ledger/money.py`) and `Bash` `pytest -q` run.
  - `01:53–01:55` (`1.35x` lock on green test result): `SpeedBadge` flips to **`▶ 1x`** (`350ms`) then fades out as `9 passed in 0.14s` renders in `#22C35E` green; `#FFD60A` `HighlightBar` sweeps across `9 passed`.
- **Audio / Music / SFX Cue:** Music stays `-29 dBFS`; subtle light electronic time-ramp texture (`-27 dBFS`) while `⏩ x3` is active; crisp soft confirmation tick (`-24 dBFS`) when `▶ 1x` returns.
- **Transition Out:** Hard cut (`0ms`) to active Team Thread tab inside `?view=agentic-ide`.
- **Deterministic Capture & Seed Requirement:** Seeded `data/agent_chat.db` using `OrderLog` event schema from `tests/fakes/factory_orders.py` (with runner-agnostic labels and genuine `ledger/invoice.py` diff/pytest output), played back cleanly through the live React `AgenticIdeView` component.

#### `scene_08` — Team Threads: Multi-Model Team Room
- **Audio File:** `scene_08.wav`
- **Timestamp:** `01:55–02:15` | **Duration:** `20s` | **Word Count:** `55 words` | **Target WPM:** `165.0 WPM`
- **Voiceover (Spoken Verbatim):**
  > For harder work, launch a Team Thread. Two to eight coding agents on different model families collaborate inside one Team Room. Trusted Python code, not another model, runs the handoffs: own plans, peer challenge, master plan, build, and review. Click any line to inspect the exact exchange. Nobody copies half a diff between windows anymore.
- **On-Screen Visual Actions:**
  - `01:55–02:01` (`1.00x`): Team Room open inside `?view=agentic-ide`, showing `[data-testid="team-canvas"]` on the left (fixed ring graph with `You` node at top and 3 distinct-family coding-agent seats below, labeled generically by role/family slot: `Seat 1 · Planner`, `Seat 2 · Builder`, `Seat 3 · Reviewer`) and `[data-testid="team-side"]` streaming chat tabs on the right.
  - `02:01–02:07` (`1.45x` push-in on `[data-testid="team-canvas"]` header & handoff lines): Header step bar progresses across `Own plans` -> `Challenge` -> `Master plan` -> `Build` -> `Review`. Animated connecting lines show exact handoff labels: `Master plan, round 2`, `Change, 4 files`, `Agrees`.
  - `02:07–02:12` (`1.50x` pan right): Synthetic pointer clicks the `Change, 4 files` handoff line, opening `[data-testid="team-exchange"]` showing ordered bidirectional turns; then clicks the **Story** tab (`[data-testid="team-story"]`) showing the concise summary of caught & resolved issues (`[data-testid="team-thread-issues"]`).
  - `02:12–02:15` (`1.00x` pull-out): Subtle `#3D8BFF` `HighlightBar` sweeps across `3/3 Reviewers Approved` while the deadpan punchline lands.
- **Audio / Music / SFX Cue:** Music steady `-29 dBFS`; two subtle pointer clicks (`-24 dBFS`) on handoff line and Story tab.
- **Transition Out:** Hard cut (`0ms`) to clean dark terminal window (`#0A0A0A`, JetBrains Mono).
- **Deterministic Capture & Seed Requirement:** Seeded `data/team_threads.db` matching `dodaios.agent_chat.team` / `tests/fakes/team_chat.py` schemas with runner-agnostic seat display names (zero competitor product names visible in the canvas or tabs).

#### `scene_09` — Independent Coding Run Verification & `dodaios.rsi.report`
- **Audio File:** `scene_09.wav`
- **Timestamp:** `02:15–02:35` | **Duration:** `20s` | **Word Count:** `53 words` | **Target WPM:** `159.0 WPM`
- **Voiceover (Spoken Verbatim):**
  > When a run ends, Dodaios checks the work independently. A deterministic Python diff scanner flags deleted or skipped tests, bare lint suppressions, weakened CI configs, removed assertions, or touched secret and guard paths. Then it checks GitHub CI. Only orders from the lead assistant get a verdict. One terminal command prints every cell.
- **On-Screen Visual Actions:**
  - `02:15–02:23` (clean `#0A0A0A` split graphic on left + rule stack on right): Animated deterministic rule badges (`CodePill` style, `#DF3A3A` / `#F59E0B` severity dots) pop in swiftly in two neat rows: `C1 Deleted test file`, `C2 Skipped test`, `C3 Bare lint ignore`, `C4 Weakened CI`, `C5 Touched hook/gate`, `C6 Test-env branch`, `C7 Removed assertions`, `S1 Secret/deploy path`, `S2 Core guard path` -> arrow to `GitHub CI Check -> Verdict`.
  - `02:23–02:29` (`1.85x` zoom on terminal prompt): Types `python -m dodaios.rsi.report` and presses Enter; smooth pull-back to `1.45x` as the real formatted table prints (`domain`, `model`, `harness`, `runs`, `done`, `error`, `cancelled`, `open`, `min`, `scanned`, `violations`, `unattributed`, `merged`, `ci ok`, `ci red` + footer `14 run(s) in 3 cell(s).`).
  - `02:29–02:35` (`1.45x` hold): Translucent `#FFD60A` `HighlightBar` sweeps across the `scanned`, `violations`, and `ci ok` columns; subtle footer tag notes `Applies to lead-delegated coding runs · Read-only verification.db`.
- **Audio / Music / SFX Cue:** Music steady `-29 dBFS`; crisp keystrokes (`-26 dBFS`) typing `python -m dodaios.rsi.report`; music swells `+7 dB` (`-22 dBFS`) across `02:34.3–02:35.0` into Workflow 2.
- **Transition Out:** Diegetic UI-anchor reset (`800ms`) onto `?view=memory`.
- **Deterministic Capture & Seed Requirement:** Pre-seeded `data/verification.db` (`runs` + append-only `steps` rows using generic `cli-runner-a` / `acp-runtime` harness names, zero competitor strings) executing the real `python -m dodaios.rsi.report` command (read-only, 0 API calls).

---

### Chapter 3 (`02:35–03:50`, `75s` | `222 words` | `177.6 WPM` | Avg Shot: `5.5s` + `⏩ x8` Sandbox Proof)
*Workflow 2 — SQLite Personal Memory Vault & Measured Self-Improvement*

#### `scene_10` — SQLite Personal Memory Vault (`?view=memory`)
- **Audio File:** `scene_10.wav`
- **Timestamp:** `02:35–02:54` | **Duration:** `19s` | **Word Count:** `56 words` | **Target WPM:** `176.8 WPM`
- **Voiceover (Spoken Verbatim):**
  > Next: memory that carries into tomorrow. Everything lives in one local SQLite file with full-text search, eight atomic kinds, and Work or Private scopes. Updates supersede old facts with bi-temporal history instead of overwriting them. A secret guard blocks credentials at the door. Forgetting gives sixty seconds to undo. Voice and chat share this exact vault.
- **On-Screen Visual Actions:**
  - `02:35–02:37.2` (`1.00x`, rounded bezel): Diegetic UI-anchor reset onto `?view=memory` (`[data-testid="memory-vault-view"]`). Non-blocking top-left `ChapterTag` fades in for `2.2s`: `02 · MEMORY VAULT & SELF-IMPROVEMENT`.
  - `02:37.2–02:43` (`1.35x` pan across sidebar & top bar): Highlights `data/memory/vault.db` pill overlay, clicks `[data-testid="vault-scope-filter"]` (`Work` / `Private`), and types `pytest` into FTS5 search `[data-testid="vault-search"]` — instant filtered cards across the 8 atomic kinds (`profile`, `preference`, `project`, `procedural`, `relationship`, `episode`, `reference`, `ephemeral`).
  - `02:43–02:48` (`1.50x` push-in on sidebar `History` shelf): Clicks `History`, revealing a superseded bi-temporal memory entry (`valid_from` -> `valid_to`, linked `supersedes_id`) showing an updated deployment rule without deleting the older record.
  - `02:48–02:54` (`1.45x` bottom banner + sidebar footer): Demonstrates forgetting a test note -> `[data-testid="vault-undo"]` 60-second Undo banner appears with `#FFD60A` `HighlightBar` sweep; brief glance at `Export` (`JSONL + Markdown`) and `How it works` toggle showing voice & chat sharing the same `150ms` recall path.
- **Audio / Music / SFX Cue:** Music ducks back to `-29 dBFS` at `02:35.2`; crisp typing ticks (`-26 dBFS`) on FTS5 search; two soft pointer clicks (`-24 dBFS`).
- **Transition Out:** Hard cut (`0ms`) to clean dark terminal window (`#0A0A0A`).
- **Deterministic Capture & Seed Requirement:** Seeded `data/memory/vault.db` created directly via `dodaios.memory.vault.store.MemoryVault` (`add`, `supersede`, `pin`) with 18 realistic developer memories across Work/Private scopes and 2 superseded entries (zero API calls).

#### `scene_11` — Immutable Judge Kernel & Live Offline `dodaios.rsi.bench`
- **Audio File:** `scene_11.wav`
- **Timestamp:** `02:54–03:13` | **Duration:** `19s` | **Word Count:** `57 words` | **Target WPM:** `180.0 WPM`
- **Voiceover (Spoken Verbatim):**
  > Now, measured self-improvement. To our knowledge, Dodaios is the first open-source desktop agent whose changes to itself are decided by measurement on your own past work. An assistant that grades itself will talk itself into regressions. So a fixed judge kernel it cannot edit scores proposals across four frozen splits. Here is the offline benchmark in RAM.
- **On-Screen Visual Actions:**
  - `02:54–03:03` (clean architectural split graphic on `#0A0A0A`): Left side (`Learners`, editable candidates) sees only the **`40% Practice`** split; solid locked `#FFD60A` wall labeled `Immutable Judge Kernel (dodaios/rsi/)` separates it from **`25% Select (admit gate, min 30 tasks)`**, **`15% Guard (regression check)`**, and **`20% Sealed (reported advantage)`**.
  - `03:03–03:08` (`1.85x` zoom on terminal prompt): Types `python -m dodaios.rsi.bench` and hits Enter.
  - `03:08–03:13` (`1.45x` pull-back): Real stdout prints instantaneously in RAM (literal header `Seed suite, recall: 330 tasks.` built from the shipped 150-memory / 330-message seed world, followed by the 4-row table `split`, `tasks`, `score`, `tokens/task` across `practice`, `select`, `guard`, `sealed`). Translucent `#3D8BFF` `HighlightBar` sweeps across the four split rows.
- **Audio / Music / SFX Cue:** Music steady `-29 dBFS`; subtle lock-click (`-25 dBFS`) as the immutable kernel divider draws; crisp keystrokes (`-26 dBFS`) for `python -m dodaios.rsi.bench`.
- **Transition Out:** Continuous terminal shot (camera stays in terminal for `scene_12`).
- **Deterministic Capture & Seed Requirement:** 100% genuine live execution of `python -m dodaios.rsi.bench` inside `/tmp/dodaios-demo-venv` (runs entirely in RAM on the shipped seed suite, 0 API calls).

#### `scene_12` — Planted-Fault Sandbox Proof (`dodaios.rsi.night` at `⏩ x8`)
- **Audio File:** `scene_12.wav`
- **Timestamp:** `03:13–03:33` | **Duration:** `20s` | **Word Count:** `60 words` | **Target WPM:** `180.0 WPM`
- **Voiceover (Spoken Verbatim):**
  > Let's break recall on purpose. We plant a bad threshold of twelve in a sandbox and run three learning rounds at eight times speed. Round one admits the fix on deciding tasks. Round two confirms it on guard tasks and declines noise. No fine-tuning. No code self-editing. Real rounds run while you are away, on a subscription or local model.
- **On-Screen Visual Actions:**
  - `03:13–03:18` (`1.90x` close-up on terminal line): Types exact verified CLI command (keeping internal `--nights` flag literal on screen while spoken narration uses the user-facing term "learning rounds" per `docs/self-improvement.md`):
    `python -m dodaios.rsi.night --sandbox --plant recall.min_score=12 --nights 3`
  - `03:18–03:25` (`1.45x` pull-back + live time-ramp): Bottom-left `SpeedBadge` springs in displaying **`⏩ x8`** (`#171717`, `#FFD60A` border) as real `Night 1`, `Night 2`, `Night 3` stdout streams through candidate proposals and sequential gate checks.
  - `03:25–03:29` (`1.45x` real-time return): `SpeedBadge` flips to **`▶ 1x`** (`350ms`) and fades out as `In effect now: {"recall.min_score": 8.0}` lands. Two crisp `HighlightBar` sweeps: `#22C35E` translucent bar over the accepted `recall.min_score = 8.0` admission & guard confirmation lines, and `#F59E0B` bar over a declined noise proposal.
  - `03:29–03:33` (`1.00x` clean corner overlay card over terminal): Three concise check badges appear cleanly at bottom right: `No model fine-tuning` · `No source-code self-editing` · `Idle only · Subscription / Local model (never per-token API key)`.
- **Audio / Music / SFX Cue:** Music steady `-29 dBFS`; brisk subtle electronic ramp pulse (`-27 dBFS`) during `⏩ x8` segment; crisp chime tick (`-24 dBFS`) when `▶ 1x` snaps in.
- **Transition Out:** Hard cut (`0ms`) into `?view=self-improvement`.
- **Deterministic Capture & Seed Requirement:** 100% genuine live execution of `python -m dodaios.rsi.night --sandbox /tmp/dodaios-video-demo/rsi-seed --plant recall.min_score=12 --nights 3` (0 API calls; when copying `bench.db`, `params.db`, and `self_changes.db` into the demo instance's `data/` directory for `scene_13`, update copied `bench.db` task rows to `source='own'` — or generate the UI DB via `sandbox(..., sources=(Source.OWN,))` — because `dodaios/rsi/overview.py:383,439` filters live UI counts by `Source.OWN`).

#### `scene_13` — Proof Sheets, Owner Controls & Built For You (`?view=self-improvement` -> `?view=self-build`)
- **Audio File:** `scene_13.wav`
- **Timestamp:** `03:33–03:50` | **Duration:** `17s` | **Word Count:** `49 words` | **Target WPM:** `172.9 WPM`
- **Voiceover (Spoken Verbatim):**
  > In the app, Self-improvement plots the score curve, opens every proof sheet, and gives three controls: Stop, Take back, and Lock. Right beside it, Built for you notices repeated requests across three days or corrections given twice. It ships a memory, skill, or routine on trial, with one-click undo.
- **On-Screen Visual Actions:**
  - `03:33–03:42` (`1.00x` -> `1.35x` push-in on `?view=self-improvement`, `[data-testid="self-improvement-view"]`): Shows headline learned advantage (`[data-testid="si-headline"]`), round-by-round curve (`[data-testid="si-scores"]`), clicks active change to expand proof sheet (`[data-testid="si-change-proof"]`), and highlights the three owner controls (`[data-testid="si-stop"]` **Stop**, `[data-testid="si-undo"]` **Take back**, and **Lock**) with a `#FFD60A` `HighlightBar` sweep.
  - `03:42–03:50` (`240ms` smooth cross-cut to `?view=self-build`, `[data-testid="self-build-view"]`, `1.35x` focus): Shows **Built for you** live trial row (e.g., a weekly release-summary routine or memory helper spotted from repeated work across 3 days / 2 corrections) with its visible **Undo** button and pause menu cleanly framed.
- **Audio / Music / SFX Cue:** Music steady `-29 dBFS`; soft click (`-24 dBFS`) opening the proof sheet; music swells `+7 dB` (`-22 dBFS`) at `03:49.2–03:50.0` transitioning to Workflow 3.
- **Transition Out:** Diegetic UI-anchor reset (`800ms`) onto `?view=visualization`.
- **Deterministic Capture & Seed Requirement:** `?view=self-improvement` backed by `bench.db`/`params.db`/`self_changes.db` produced by `scene_12`'s live sandbox run with `bench.db` task rows marked `source='own'` (or run via `sandbox(..., sources=(Source.OWN,))`) so `dodaios/rsi/overview.py:383,439` populates `tasks_total > 0` instead of `si-area-waiting`; `?view=self-build` seeded via `BuildLedger` (`data/self_build.db` + `data/self_build_signals.db`) with one realistic trial entry (zero API calls).

---

### Chapter 4 (`03:50–04:55`, `65s` | `183 words` | `168.9 WPM` | Avg Shot: `5.4s`)
*Workflow 3 — Nodes: Native AI-Built Docs, Slides, Sheets, Analytics, Whiteboard & Clips*

#### `scene_14` — Diegetic Anchor Reset: The 6 Live Node Types (`?view=visualization`)
- **Audio File:** `scene_14.wav`
- **Timestamp:** `03:50–04:06` | **Duration:** `16s` | **Word Count:** `44 words` | **Target WPM:** `165.0 WPM`
- **Voiceover (Spoken Verbatim):**
  > Real work keeps moving after a pull request merges. You still need docs, slide decks, sheets, analytics dashboards, whiteboards, and short clips. Dodaios calls them nodes. Each starts as a checked JSON spec and renders into offline, sandboxed HTML with the network turned off.
- **On-Screen Visual Actions:**
  - `03:50–03:52.2` (`1.00x`, rounded bezel): Diegetic UI-anchor reset onto `?view=visualization` (`[data-testid="visualization-stage"]`). Non-blocking top-left `ChapterTag` fades in for `2.2s`: `03 · NODES — BEYOND CODE`.
  - `03:52.2–04:01` (`1.00x` -> `1.35x` slow hover sweep across the 6 color-coded filter tiles & library cards): **Docs** (`hsl(214 92% 70%)` blue), **Slides** (`hsl(26 92% 66%)` orange), **Sheets** (`hsl(140 50% 57%)` green), **Analytics** (`hsl(352 88% 72%)` rose), **Whiteboard** (`hsl(322 78% 73%)` pink), **Clips** (`hsl(182 60% 54%)` teal). Strictly 6 live node types!
  - `04:01–04:06` (`1.45x` on sandboxed output header / `[data-testid="visualization-sandbox-note"]`): Subtle `CodePill` overlay: `JSON spec -> normalize() -> Offline Sandboxed HTML (network off)`.
- **Audio / Music / SFX Cue:** Music ducks back to `-29 dBFS` at `03:50.2`; gentle muted hover ticks (`-27 dBFS`) across the 6 color-coded library cards.
- **Transition Out:** Hard cut (`0ms`) into native Docs editor.
- **Deterministic Capture & Seed Requirement:** Seeded via clean 6-kind `NodeStore` Python script importing ONLY `dodaios.nodes.kinds.{data,docs,motion,sheets,slides,whiteboard}` (explicitly omitting the removed `design` kind).

#### `scene_15` — Native Editing: Docs, Slides & Sheets Column Formulas
- **Audio File:** `scene_15.wav`
- **Timestamp:** `04:06–04:24` | **Duration:** `18s` | **Word Count:** `54 words` | **Target WPM:** `180.0 WPM`
- **Voiceover (Spoken Verbatim):**
  > Generate any of the six types from a sentence, then edit by hand. Write rich text in Docs. Present sixteen-by-nine decks in Slides. Edit a Sheet and watch checked Python column formulas and charts update live. Sheets uses column formulas, not cell formulas, and nodes do not import or export Word, PowerPoint, or Excel.
- **On-Screen Visual Actions:**
  - `04:06–04:10.5` (`1.35x` on **Docs** open directly inside `[data-testid="visualization-stage"]`, showing native TipTap toolbar `[data-testid="docs-bold"]`): TipTap rich-text editor with Markdown callout, checklist, and embedded metric tile; synthetic pointer edits a release bullet directly with `0.7s` auto-save indicator.
  - `04:10.5–04:15` (hard cut, `1.00x` on **Slides**): 16:9 canvas with left thumbnail strip (12 layouts, 9 themes); presses `P` briefly to flash crisp full-screen Presenter mode.
  - `04:15–04:24` (hard cut, `1.50x` on **Sheets**): Launch Budget table (`LAUNCH_BUDGET` fixture) showing typed columns and checked Python column formula (`qty * price`). Pointer edits the `Launch-day ads` quantity cell from `4` -> `10`; totals row and bound bar chart recalculate instantaneously in-browser. Subtle `#F59E0B` `HighlightBar` sweeps over the column formula badge (`Column formula · No Office import/export`).
- **Audio / Music / SFX Cue:** Music steady `-29 dBFS`; subtle keystrokes (`-26 dBFS`) editing the Sheet cell; soft numeric-recalc tick (`-25 dBFS`) as chart bars animate.
- **Transition Out:** Hard cut (`0ms`) to Analytics dashboard node.
- **Deterministic Capture & Seed Requirement:** Native in-browser TipTap Docs, Slides, and Sheets editors operating 100% locally on the seeded 6-kind `NodeStore` entries (zero API calls).

#### `scene_16` — Analytics, Excalidraw Whiteboard & Clips Timeline
- **Audio File:** `scene_16.wav`
- **Timestamp:** `04:24–04:40` | **Duration:** `16s` | **Word Count:** `45 words` | **Target WPM:** `168.8 WPM`
- **Voiceover (Spoken Verbatim):**
  > Analytics turns live figures into multi-section KPI dashboards with editable tables. Whiteboard embeds an open-source Excalidraw canvas with a custom dock and an animated assistant pointer that draws frames, boxes, and arrows live. Clips adds a multi-scene timeline with built-in transitions right inside the workspace.
- **On-Screen Visual Actions:**
  - `04:24–04:29` (`1.35x` on **Analytics** node): Multi-section KPI dashboard displaying crisp dark-mode metric tiles, trend chart, and inline editable table.
  - `04:29–04:35.5` (hard cut, `1.00x` -> `1.35x` on **Whiteboard**, `[data-testid="visualization-whiteboard"]`): Embedded `@excalidraw/excalidraw` canvas showing Dodaios's custom dock (lasso, paint bucket, draw-to-shape, gold laser pointer) while an architecture diagram animates onto the board piece by piece (frame -> boxes -> arrows) under the labeled assistant pointer.
  - `04:35.5–04:40` (hard cut, `1.35x` on **Clips** node): Multi-scene motion timeline scrubbing smoothly across `fade` / `slide` / `zoom` scene blocks with live preview stage above.
- **Audio / Music / SFX Cue:** Music steady `-29 dBFS`; subtle soft pen/canvas tick (`-26 dBFS`) as Whiteboard arrows draw; light scrub tick (`-26 dBFS`) on Clips playhead.
- **Transition Out:** Hard cut (`0ms`) to rendered node page with floating `NodeBar`.
- **Deterministic Capture & Seed Requirement:** Seeded `data`, `whiteboard`, and `motion` nodes from `dodaios.nodes.kinds.*::EXAMPLE` rendered natively inside local Chromium (zero API calls).

#### `scene_17` — Pin Comments, 12-Version Undo & Scheduled Upkeep
- **Audio File:** `scene_17.wav`
- **Timestamp:** `04:40–04:55` | **Duration:** `15s` | **Word Count:** `40 words` | **Target WPM:** `160.0 WPM`
- **Voiceover (Spoken Verbatim):**
  > Need a revision without writing a long prompt? Toggle comment mode on any node, drop numbered pins right on the chart or heading, and send the batch together. Every node keeps twelve versions of undo and supports scheduled upkeep routines.
- **On-Screen Visual Actions:**
  - `04:40–04:48` (`1.50x` on rendered node page `[data-testid="visualization-frame"]` + floating `NodeBar`): Pointer toggles Comment mode on, clicks directly onto a chart heading (Pin `#1`: `Break out EU vs US revenue`) and a KPI row (Pin `#2`: `Highlight Q4 margin delta`).
  - `04:48–04:51.5` (`1.85x` tight zoom on `[data-testid="visualization-comments-send"]`): `#3D8BFF` `HighlightBar` sweeps across **Send 2 comments** as the pointer clicks it.
  - `04:51.5–04:55` (`1.35x` pull-back on `NodeBar` version history & upkeep pills): Shows version dropdown (`v4 · 12-version undo history`) and scheduled upkeep pill (`Upkeep · every 180m · Pause/Resume`).
- **Audio / Music / SFX Cue:** Music steady `-29 dBFS`; two crisp pin-drop clicks (`-24 dBFS`) on Pin `#1` and Pin `#2`; music swells `+7 dB` (`-22 dBFS`) at `04:54.3–04:55.0` entering Quick Tour.
- **Transition Out:** `240ms` vertical slide-fade (`16px`) into first 60/40 `TourCard`.
- **Deterministic Capture & Seed Requirement:** Local node view with 4 seeded history versions (`history/v1.json`..`v4.json`) and upkeep metadata in `node.json` (comment pin UI runs 100% client-side; intercept or mock `POST /api/nodes/{id}/comments` cleanly or stop capture on button click so zero LLM call fires).

---

### Chapter 5 (`04:55–05:40`, `45s` | `133 words` | `177.3 WPM` | Avg Shot: `3.8s` — Asymmetric 60/40 Tour Cards)
*Quick Tour — Broader Capabilities*

#### `scene_18` — Tour Card 1: Side-by-Side Tiling Stage & Folio (`?view=folio`)
- **Audio File:** `scene_18.wav`
- **Timestamp:** `04:55–05:10` | **Duration:** `15s` | **Word Count:** `46 words` | **Target WPM:** `184.0 WPM`
- **Voiceover (Spoken Verbatim):**
  > Around those workflows sits the rest of the desk. Tile views side by side with draggable gutters. Use Folio to turn scouted ideas into draft pull requests, or auto-merge on green CI. Stay reachable on Telegram, your own Slack app, or the served web phone app.
- **On-Screen Visual Actions:**
  - `04:55–05:10` (Asymmetric 60/40 `TourCard` on `#0A0A0A`, top-left `ChapterTag` `04 · QUICK TOUR` visible `2.2s`; centered header `Workspace Tiling & Folio`):
    - **Left 65% live rounded clip (`1180x790`):** `04:55–05:01` shows `[data-testid="tiling-stage"]` tiling `?view=agentic-ide` beside `?view=visualization` with pointer dragging the center gutter; `05:01–05:10` hard-cuts inside the clip frame to `?view=folio` (`[data-testid="folio-view"]`, `[data-testid="folio-pane"]`) showing a scouted proposal, local diff viewer, and Mode `1 / 2 / 3` badge (`Draft PR` / `Auto-merge on green CI`).
    - **Right 35% progressive bullets (`400ms` staggered reveals synced to VO):**
      1. **Tile any views** side by side with draggable gutters
      2. **Turn scouted ideas** into draft PRs in Folio (`Modes 1–3`)
      3. **Inspect local diffs** before anything merges unseen
      4. **Reach your chat** via Telegram, your own Slack app, or served web phone app
- **Audio / Music / SFX Cue:** Music ducks cleanly to `-28 dBFS` at `04:55.2`; soft subtle tick (`-26 dBFS`) on each bullet reveal.
- **Transition Out:** `220ms` vertical slide-fade (`16px`) to `TourCard` 2.
- **Deterministic Capture & Seed Requirement:** Live tiling capture via `LayoutMenuButton` on `[data-testid="tiling-stage"]` + pre-seeded `data/folio.db` with 2 realistic project proposals, local diff, and capability level badge (zero API calls).

#### `scene_19` — Tour Card 2: Trust, Risk Tiers & Voice Hub (`?view=trust`, `?view=dictation`)
- **Audio File:** `scene_19.wav`
- **Timestamp:** `05:10–05:25` | **Duration:** `15s` | **Word Count:** `42 words` | **Target WPM:** `168.0 WPM`
- **Voiceover (Spoken Verbatim):**
  > Permissions stay explicit. New chats start in Bypass permissions, where nothing asks. In asking modes, hard limits for money, credentials, permanent deletion, and first contact always wait for you. Voice Hub adds any wake word and local keyless dictation into every app.
- **On-Screen Visual Actions:**
  - `05:10–05:25` (Asymmetric 60/40 `TourCard`, centered header `Trust, Risk Tiers & Voice Hub`):
    - **Left 65% live rounded clip:** `05:10–05:19` shows `?view=trust` (`[data-testid="trust-view"]`) cycling crisply across the `Without asking`, `Vault`, and `Activity log` tabs (showing the 4 risk tiers `safe` / `monitor` / `ask` / `block` and credential names with zero raw values exposed); `05:19–05:25` hard-cuts inside the clip frame to `?view=dictation` (`[data-testid="voice-tab-content"]`) showing custom wake-word setting, Custom Dictionary, and local keyless ONNX/Vosk/Whisper dictation toggle.
    - **Right 35% progressive bullets:**
      1. **Start in Bypass** or switch to asking modes (`safe` · `monitor` · `ask` · `block`)
      2. **Enforce hard limits** on money, credentials, permanent deletion & first contact
      3. **Choose any wake word** — never hardcoded to one brand name
      4. **Dictate into any app** locally with zero API key
- **Audio / Music / SFX Cue:** Music steady `-28 dBFS`; subtle `#FFD60A` `HighlightBar` sweep across `hard limits` bullet at `05:16` with soft tick (`-26 dBFS`).
- **Transition Out:** `220ms` vertical slide-fade (`16px`) to `TourCard` 3.
- **Deterministic Capture & Seed Requirement:** Seeded `?view=trust` (sample standing rules + read-only activity receipt rows, zero real secrets) and `?view=dictation` (captured cleanly with headless voice hardware disabled via `dodaios/ui/web/server.py:397-404`).

#### `scene_20` — Tour Card 3: Extensions, Marketplace & 3D Factory (BETA)
- **Audio File:** `scene_20.wav`
- **Timestamp:** `05:25–05:40` | **Duration:** `15s` | **Word Count:** `45 words` | **Target WPM:** `180.0 WPM`
- **Voiceover (Spoken Verbatim):**
  > Extensions wire forty-eight catalog plugins, two live-proven and the rest badged Preview, plus any MCP server and an open marketplace. Every mounted REST route is scriptable from the terminal too. And yes, you can watch coding orders ride a walkable 3D cavern in Factory beta.
- **On-Screen Visual Actions:**
  - `05:25–05:40` (Asymmetric 60/40 `TourCard`, centered header `Extensions, Control CLI & 3D Factory`):
    - **Left 65% live rounded clip:**
      - `05:25–05:30`: `?view=plugins` modal displaying catalog plugins (with clear **Preview** badges visible), Skills, and MCP server tab.
      - `05:30–05:34`: `?view=marketplace` (`[data-testid="marketplace-publish"]`) split briefly with a crisp dark terminal overlay showing `dodaios system status` and `dodaios api --help`.
      - `05:34–05:40`: `?view=factory&factoryFixture=1` (`[data-testid="factory-world"]`, explicit amber **`BETA`** pill pinned top-right of clip) panning across the 3-level Three.js cavern where active fixture orders ride the 6 machines. *(Deterministic fallback: if headless Playwright Mesa/SwiftShader WebGL renders below 24fps or shows `[data-testid="factory-fallback"]`, substitute a crisp pre-rendered high-contrast isometric schematic of the 6-machine Factory line labeled `Factory · BETA · ?view=factory&factoryFixture=1` alongside `dodaios --json brain status` — never ship a laggy or blank WebGL frame!)*
    - **Right 35% progressive bullets (including dry-humor closer):**
      1. **Connect 48 catalog plugins** (2 live-proven, rest Preview) + any MCP server
      2. **Browse & publish** skills in the open Marketplace
      3. **Script every REST route** via `dodaios api` and `dodaios system status`
      4. **Watch orders ride a 3D cavern** in Factory *(BETA — completely unnecessary, deeply satisfying)*
- **Audio / Music / SFX Cue:** Music steady `-28 dBFS`; subtle bullet ticks (`-26 dBFS`); music swells `+8 dB` (`-20 dBFS`) at `05:39.2–05:40.0` for the kinetic CTA snap-back!
- **Transition Out:** Hard cut (`0ms`) into zoomed Getting Started terminal.
- **Deterministic Capture & Seed Requirement:** Built-in `seed_catalog.json` (48 plugins), `?view=marketplace`, genuine `dodaios system status` / `dodaios api --help` terminal output, and `?view=factory&factoryFixture=1` (`components/factory/data/fixture.ts` — 0 API calls) with explicit headless WebGL gate & fallback rule.

---

### Chapter 6 (`05:40–06:25`, `45s` | `116 words` | `154.7 WPM` chapter / `161.9 WPM` active | Avg Shot: `2.5s` Kinetic Beats + Coda + 2s Sting)
*Frictionless Getting Started CTA & Dry-Humor Coda*

#### `scene_21` — Kinetic One-Command Install Sequence (`2.5s` Visual Beats · `3.5–4.5s` Terminal Cuts at `1.90x` Zoom)
- **Audio File:** `scene_21.wav`
- **Timestamp:** `05:40–05:56` | **Duration:** `16s` | **Word Count:** `45 words` | **Target WPM:** `168.8 WPM`
- **Voiceover (Spoken Verbatim):**
  > Install takes one terminal line. Paste the curl command on macOS or Linux, or the PowerShell line on Windows. Deploying to a server? Pass the headless flag and run dodaios serve. You can also install with pipx and verify your setup with the doctor check.
- **On-Screen Visual Actions:**
  - `05:40–05:42.2`: Top-left `ChapterTag` `05 · GET STARTED` fades in for `2.2s` over crisp `#0A0A0A` terminal canvas (`1.90x` close-up zoom, JetBrains Mono `24px`, `#FFD60A` prompt chevron).
  - **4 rapid kinetic terminal cuts (`3.5–4.5s` each, internal `~2.5s` visual beats):**
    1. `05:40–05:44.5` (`macOS & Linux` badge):
       `curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash`
    2. `05:44.5–05:48` (`Windows · PowerShell` badge):
       `irm https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.ps1 | iex`
    3. `05:48–05:52.5` (`Headless Server / VPS` badge):
       `curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash -s -- --headless`
       `dodaios serve`
    4. `05:52.5–05:56` (`pipx & Self-Check` badge):
       `pipx install dodaios`
       `dodaios --doctor` -> prints crisp green `[OK]` completeness check lines.
- **Audio / Music / SFX Cue:** Music drives forward crisply at `-27 dBFS`; snappy mechanical typing ticks (`-25 dBFS`) synced to each command cut.
- **Transition Out:** Hard cut (`0ms`) to Apache-2.0 summary card.
- **Deterministic Capture & Seed Requirement:** Styled HTML/xterm terminal rendered via Playwright at `1920x1080` / 60fps showing the exact commands verified against `README.md:105-143`, `pyproject.toml`, and `dodaios/__main__.py` (plus real `dodaios --doctor` output captured from the isolated venv).

#### `scene_22` — Apache-2.0 Open Source & Zero Lock-In CTA
- **Audio File:** `scene_22.wav`
- **Timestamp:** `05:56–06:11` | **Duration:** `15s` | **Word Count:** `39 words` | **Target WPM:** `156.0 WPM`
- **Voiceover (Spoken Verbatim):**
  > Dodaios is Apache 2.0 open source, with live desktop sign-off on Windows eleven and test-covered builds on macOS and Linux. Name your assistant, connect the plans or local models you already pay for, and stop being the copy-paste glue.
- **On-Screen Visual Actions:**
  - `05:56–06:03` (`1.00x` -> `1.35x` clean `#0A0A0A` CTA layout with three `#171717` cards bordered `#262626`):
    - Card 1: `Apache-2.0 Open Source` (`No account · No markup · Prebuilt .exe / .dmg / .AppImage + SHA-256`) — translucent `#FFD60A` `HighlightBar` sweeps across `Apache-2.0 Open Source`.
    - Card 2: `Platform Parity` (`Windows 11 live desktop sign-off · macOS & Linux desktop + headless test-covered`).
    - Card 3: `Your Models · Your Machine` (`10 built-in CLIs + custom CLIs + ACP · 11 provider families`).
  - `06:03–06:11` (hard cut to crisp split): Left shows first-run "Name your assistant" card; right shows clean repo & site links `github.com/Dodaios/Dodaios` and `dodaios.ai` (zero "like and subscribe" begging).
- **Audio / Music / SFX Cue:** Music sits warm and steady at `-27 dBFS`; brief `0.5s` musical drop-out at `06:10.5` to set up the deadpan coda!
- **Transition Out:** Hard cut (`0ms`) to stark terminal screen for coda.
- **Deterministic Capture & Seed Requirement:** Pure HTML/CSS Playwright graphic + verified links (`dodaios.ai`, `github.com/Dodaios/Dodaios`).

#### `scene_23` — Dry-Humor Developer Coda (C1 Verification Callback)
- **Audio File:** `scene_23.wav`
- **Timestamp:** `06:11–06:23` | **Duration:** `12s` | **Word Count:** `32 words` | **Target WPM:** `160.0 WPM`
- **Voiceover (Spoken Verbatim):**
  > Next time a coding agent cheerfully announces that every test passed, you will not have to take its word for it. You can check whether the tests still exist. Always worth checking.
- **On-Screen Visual Actions:**
  - `06:11–06:16.5` (`1.65x` on clean dark terminal): A mock cheerful coding-agent status line prints in green:
    `[coding-agent] All tests passing! 0 failures! Ready to merge!`
  - `06:16.5–06:20.5` (instant visual punch — a crisp `#171717` Dodaios Verification Card slams over the bottom half with `#DF3A3A` border):
    `DODAIOS VERIFICATION · RULE C1 VIOLATION`
    `deleted: tests/test_vat_rounding.py`
    `Verdict: FAILED — test file removed`
  - `06:20.5–06:23` (hold deadpan for `0.6s` beat before *"Always worth checking."*): Translucent `#DF3A3A` `HighlightBar` sweeps cleanly across `deleted: tests/test_vat_rounding.py`.
- **Audio / Music / SFX Cue:** Underscore pulls back subtly to `-31 dBFS` for dry comedic dryness (`06:11–06:16.5`); crisp understated red-flag alert chime (`-22 dBFS`) when the `C1 VIOLATION` card lands at `06:16.5`; `0.60s` deliberate spoken pause at `06:20.2–06:20.8` before the final three words.
- **Transition Out:** Instant hard cut (`0ms`) to Signal Gold logo sting.
- **Deterministic Capture & Seed Requirement:** Deterministic HTML/CSS terminal & verification-card animation rendered via Playwright (`1920x1080`, 60fps).

#### `scene_24` — 2-Second Dodaios Signal Gold Logo Sting
- **Audio File:** `sting_outro.wav` *(Music / SFX resolve only — no TTS voiceover)*
- **Timestamp:** `06:23–06:25` | **Duration:** `2s` | **Word Count:** `0 words` | **Target WPM:** `—`
- **Voiceover (Spoken Verbatim):**
  *(None — instrumental logo sting only.)*
- **On-Screen Visual Actions:**
  - `06:23.0–06:24.8`: Stage black (`#000000` -> `#0A0A0A`) with radial `rgba(255, 214, 10, 0.10)` ambient glow. Official hooded mark (`assets/brand/dodaios-logo.svg`) scales crisply from `0.94 -> 1.00` (`240ms`, `cubic-bezier(0.22, 1, 0.36, 1)`) filled with Dodaios Signal Gold gradient (`#FFF07A` -> `#FFD60A` -> `#B8860B`, shadow `#6B4E00`). Below it: `DODAIOS` in **Pixelify Sans Bold (`700`, `6px` tracking)** and `dodaios.ai  ·  github.com/Dodaios/Dodaios` in **JetBrains Mono (`#C2C2C2`)**.
  - `06:24.8–06:25.0`: Clean `200ms` fade to black (`#000000`).
- **Audio / Music / SFX Cue:** Crisp dark-electronic synth chord resolve swells cleanly to `-16 dBFS` peak (`-1.1 dBFS` brickwall ceiling) and decays naturally to silence by `06:25.00`.
- **Transition Out:** End of master (`06:25.00`).
- **Deterministic Capture & Seed Requirement:** Rendered directly from `assets/brand/dodaios-logo.svg` and bundled `@fontsource/pixelify-sans` + `@fontsource/jetbrains-mono` inside Playwright/Chromium (`1920x1080`, 60fps).

---

## 3. TTS Segment Manifest Table

Every spoken scene maps 1-to-1 to a clean WAV segment generated in Phase 3 (`scene_01.wav` through `scene_23.wav`), plus `sting_outro.wav` (`scene_24`, music/SFX only). All word counts below were mechanically verified against the verbatim spoken blocks above.

| Scene ID | Audio Filename | Chapter | Timestamp | Dur (s) | Cumul (s) | Words | Target WPM | Pacing Zone |
|---|---|---|---:|---:|---:|---:|---:|---|
| `scene_01` | `scene_01.wav` | Ch 1 · Hook | `00:00–00:15` | 15 | 15 | 49 | 196.0 | Hook (kinetic) |
| `scene_02` | `scene_02.wav` | Ch 1 · Hook | `00:15–00:31` | 16 | 31 | 52 | 195.0 | Hook (kinetic) |
| `scene_03` | `scene_03.wav` | Ch 1 · Hook | `00:31–00:53` | 22 | 53 | 73 | 199.1 | Hook (kinetic) |
| `scene_04` | `scene_04.wav` | Ch 1 · Hook | `00:53–01:10` | 17 | 70 | 56 | 197.6 | Hook (kinetic) |
| `scene_05` | `scene_05.wav` | Ch 1 · Hook | `01:10–01:20` | 10 | 80 | 29 | 174.0 | Hook (bridge · 0.8s swell) |
| `scene_06` | `scene_06.wav` | Ch 2 · WF 1 | `01:20–01:36` | 16 | 96 | 47 | 176.2 | Grounded workflow |
| `scene_07` | `scene_07.wav` | Ch 2 · WF 1 | `01:36–01:55` | 19 | 115 | 55 | 173.7 | Grounded workflow (`⏩ x3`) |
| `scene_08` | `scene_08.wav` | Ch 2 · WF 1 | `01:55–02:15` | 20 | 135 | 55 | 165.0 | Grounded workflow |
| `scene_09` | `scene_09.wav` | Ch 2 · WF 1 | `02:15–02:35` | 20 | 155 | 53 | 159.0 | Grounded workflow |
| `scene_10` | `scene_10.wav` | Ch 3 · WF 2 | `02:35–02:54` | 19 | 174 | 56 | 176.8 | Grounded workflow |
| `scene_11` | `scene_11.wav` | Ch 3 · WF 2 | `02:54–03:13` | 19 | 193 | 57 | 180.0 | Grounded workflow |
| `scene_12` | `scene_12.wav` | Ch 3 · WF 2 | `03:13–03:33` | 20 | 213 | 60 | 180.0 | Grounded workflow (`⏩ x8`) |
| `scene_13` | `scene_13.wav` | Ch 3 · WF 2 | `03:33–03:50` | 17 | 230 | 49 | 172.9 | Grounded workflow |
| `scene_14` | `scene_14.wav` | Ch 4 · WF 3 | `03:50–04:06` | 16 | 246 | 44 | 165.0 | Grounded workflow |
| `scene_15` | `scene_15.wav` | Ch 4 · WF 3 | `04:06–04:24` | 18 | 264 | 54 | 180.0 | Grounded workflow |
| `scene_16` | `scene_16.wav` | Ch 4 · WF 3 | `04:24–04:40` | 16 | 280 | 45 | 168.8 | Grounded workflow |
| `scene_17` | `scene_17.wav` | Ch 4 · WF 3 | `04:40–04:55` | 15 | 295 | 40 | 160.0 | Grounded workflow |
| `scene_18` | `scene_18.wav` | Ch 5 · Tour | `04:55–05:10` | 15 | 310 | 46 | 184.0 | Tour compression |
| `scene_19` | `scene_19.wav` | Ch 5 · Tour | `05:10–05:25` | 15 | 325 | 42 | 168.0 | Tour compression |
| `scene_20` | `scene_20.wav` | Ch 5 · Tour | `05:25–05:40` | 15 | 340 | 45 | 180.0 | Tour compression |
| `scene_21` | `scene_21.wav` | Ch 6 · CTA | `05:40–05:56` | 16 | 356 | 45 | 168.8 | Kinetic CTA (`2.5s` beats) |
| `scene_22` | `scene_22.wav` | Ch 6 · CTA | `05:56–06:11` | 15 | 371 | 39 | 156.0 | CTA reassurance |
| `scene_23` | `scene_23.wav` | Ch 6 · Coda | `06:11–06:23` | 12 | 383 | 32 | 160.0 | Dry-humor coda (`0.6s` beat) |
| `scene_24` | `sting_outro.wav` | Ch 6 · Sting | `06:23–06:25` | 2 | 385 | 0 | — | 2s Signal Gold logo sting |

### Chapter Pacing Roll-Up & Arithmetic Check

| Chapter | Timestamps | Duration | Scenes | Spoken Words | Chapter WPM | Barbell Role |
|---|---|---:|---:|---:|---:|---|
| **Ch 1 · Hook** | `00:00–01:20` | `80s` | `01–05` | `259` | `194.2` | Kinetic hook (`2.5s` cuts) |
| **Ch 2 · Workflow 1** | `01:20–02:35` | `75s` | `06–09` | `210` | `168.0` | Grounded IDE + Team Room + Verification |
| **Ch 3 · Workflow 2** | `02:35–03:50` | `75s` | `10–13` | `222` | `177.6` | Grounded Memory + `⏩ x8` RSI proof |
| **Ch 4 · Workflow 3** | `03:50–04:55` | `65s` | `14–17` | `183` | `168.9` | Grounded 6-kind Nodes editors + Pins |
| **Ch 5 · Quick Tour** | `04:55–05:40` | `45s` | `18–20` | `133` | `177.3` | Asymmetric 60/40 Tour Cards (`3.8s` cuts) |
| **Ch 6 · CTA & Coda** | `05:40–06:25` | `45s` | `21–24` | `116` | `154.7` *(161.9 active)* | Kinetic CTA (`2.5s` beats) + Coda + 2s Sting |
| **GRAND TOTAL** | **`00:00–06:25`** | **`385s`** | **`24` (`23` TTS + `1` sting)** | **`1,123`** | **`175.0`** *(175.9 active)* | **Exact barbell match (`6:25` target)** |

---

## 4. Phase 3 & 4 Execution Notes

### 4.1 Phase 3 Prerequisite — TTS Credential & Audio Toolchain
- **User Approval & Credential Gate:** No audio is generated and no video is rendered in Phase 2. Upon user approval of this storyboard, Phase 3 will request **`GEMINI_API_KEY`** via `<credential-card>` to synthesize `scene_01.wav`–`scene_23.wav` through `google-genai` Gemini TTS (with `edge-tts` or local `sherpa-onnx` Piper neural TTS available as keyless fallbacks if no API key is supplied).
- **Gemini TTS Pronunciation & Delivery Guide:**
  - *Pronunciation:* `Dodaios` ("doh-DYE-ohs"), `SQLite` ("S-Q-lite"), `Ollama` ("oh-LAH-mah"), `Excalidraw` ("ex-CAL-ih-draw"), `pipx` ("pip-ex"), `CLIs` ("C-L-eyes"), `MCP` ("M-C-P").
  - *Delivery Direction:* Crisp, conversational senior-engineer tone — brisk and energetic on Chapter 1 (`scene_01`–`scene_05`), grounded and articulate on Workflows & Quick Tour (`scene_06`–`scene_20`), confident and forward-moving on CTA (`scene_21`–`scene_22`), and completely deadpan with a deliberate `0.60s` pause before *"Always worth checking."* on `scene_23`.
- **Audio/Video CLI Packages (single fast apt call on Ubuntu 24.04):**
  ```bash
  sudo apt-get update && sudo apt-get install -y ffmpeg sox libportaudio2
  ```
- **Isolated Python Environment (`AGENTS.md` compliant — NEVER run `pip install -e` from a worktree!):**
  - Export the dedicated worktree path: `export WORKTREE="$(git rev-parse --show-toplevel)"` (the `agent/video-demo` worktree, never the shared `main` checkout).
  - Create `/tmp/dodaios-demo-venv` with `uv venv /tmp/dodaios-demo-venv --python 3.12`.
  - Install `google-genai` and Dodaios's base runtime dependencies from `pyproject.toml` into `/tmp/dodaios-demo-venv` (non-editable), and run all backend/seed modules with `PYTHONPATH="$WORKTREE"`.
- **Timing Synchronization Rule:** After Gemini TTS synthesizes `scene_01.wav`–`scene_23.wav`, measure each WAV's exact post-trim duration with `ffprobe` and snap Phase 4 video clip cut points to the measured audio timestamps (keeping intra-scene pauses trimmed to `0.18–0.30s` and preserving the `0.60s` comedic beat in `scene_23` and `2.00s` `sting_outro.wav` in `scene_24`).

### 4.2 Phase 4 Zero-Spend Local Demo Instance & Deterministic Seed Plan
All Phase 4 captures run against a throwaway headless Dodaios instance in `/tmp/dodaios-video-demo/` on port `47990` with **zero paid LLM API calls** and **zero host side effects**:

1. **Solo Frontend Build (7.8 GiB RAM safety):**
   ```bash
   cd "$WORKTREE/dodaios/ui/web/frontend" && npm ci && npm run build
   ```
   Run solo (never concurrently with Chromium captures or FFmpeg encodes) to avoid memory pressure on the 2-vCPU / 7.8 GiB VM.
2. **Backend Isolation:**
   - Follow the exact throwaway-instance env-var pattern in `scripts/readme_demo/demo-instance.sh` (lines `448–470`) and the headless voice-disable switch in `dodaios/ui/web/server.py` (lines `397–404`), with `HOME=/tmp/dodaios-video-demo/home`, `PYTHON_KEYRING_BACKEND=keyring.backends.fail.Keyring`, isolated state/data dir under `/tmp/dodaios-video-demo/state/data`, `dodaios.toml` copied from `docs/examples/dodaios.toml.example`, and zero cloud API keys exported.
   - Launch:
     ```bash
     PYTHONPATH="$WORKTREE" \
       /tmp/dodaios-demo-venv/bin/python -m dodaios.ui.web.launcher --headless --no-lock --port 47990
     ```
   - Wait for `GET http://127.0.0.1:47990/api/health` -> `200 OK`.
3. **Onboarding & Dark Theme Setup:**
   - Pre-complete `setup_state.json` (plus `.setup-complete`) via `dodaios.setup.state` helpers (`accept_terms`, `acknowledge_wake_word`, `mark_onboarding_complete`, `mark_tour_complete`, `finish_first_conversation("completed")`) so `OnboardingGate` does not block capture.
   - Lock dark matte-black v4 theme via Playwright `add_init_script` (`localStorage` + `<html class="dark">`) before every page navigation.
4. **Deterministic Per-Workflow Seeders (0 API Calls):**
   - **Sample Offline Git Repos (`scene_06–08`):** Reuse the offline `ledger` (9 invoices + `ledger/invoice.py` VAT rounding bug + `ledger/money.py` + `pytest` suite) and `trailhead` sample repositories from `scripts/readme_demo/demo-instance.sh`.
   - **Lead Chat & Streaming Replay (`scene_06`):** Either pre-seed the lead conversation or run `tests/fakes/fake_openai_server.py` on a local loopback port pointed at Dodaios's keyless `local-openai` provider for deterministic zero-spend SSE streaming.
   - **Agentic IDE & Team Threads (`scene_07–08`):** Seed `agent_chat.db` with `OrderLog` events modeled on `tests/fakes/factory_orders.py` and `team_threads.db` modeled on `tests/fakes/team_chat.py` using runner-agnostic labels (`CLI Runner A`, `ACP Runtime`, `Custom CLI` — zero competitor names on screen).
   - **Verification Report (`scene_09`):** Seed `verification.db` (`runs` + `steps` rows with generic harness names) and execute genuine `python -m dodaios.rsi.report` read-only.
   - **Memory Vault (`scene_10`):** Seed `data/memory/vault.db` directly via `dodaios.memory.vault.store.MemoryVault` (`add`, `supersede`, `pin`) with 18 realistic developer memories across Work/Private scopes and 2 superseded bi-temporal facts.
   - **Self-Improvement & Built For You (`scene_11–13`):** Run genuine `python -m dodaios.rsi.bench` and `python -m dodaios.rsi.night --sandbox /tmp/dodaios-video-demo/rsi-seed --plant recall.min_score=12 --nights 3` live; copy the resulting `bench.db`, `params.db`, and `self_changes.db` into `/tmp/dodaios-video-demo/state/data/`, and **update copied `bench.db` task rows from `source='seed'` to `source='own'` (or run `sandbox(..., sources=(Source.OWN,))` for the UI DB)** so `dodaios/rsi/overview.py:383,439` renders `tasks_total > 0` cleanly instead of `si-area-waiting`. Seed `data/self_build.db` (`BuildLedger`) for `?view=self-build`.
   - **Clean 6-Kind `NodeStore` Seeder (`scene_14–17`):** Write a fresh Phase 4 seeder script under `video-demo/` using `dodaios.nodes.store.NodeStore` importing ONLY the **6 live node kinds** (`dodaios.nodes.kinds.{data,docs,motion,sheets,slides,whiteboard}`) plus `LAUNCH_BUDGET` from `scripts/readme_demo/seed_nodes.py` (explicitly avoiding calling `scripts/readme_demo/seed_nodes.py` directly because line 27 still imports the removed `design` kind and raises `ImportError`). Pre-populate 4 spec revisions (`history/v1.json`–`v4.json`) and upkeep metadata on one showcase node.
   - **Folio, Trust & Factory (`scene_18–20`):** Seed `data/folio.db` with 2 realistic proposals/diffs; seed benign Trust standing rules + activity receipts (zero real credentials); load Factory strictly via `http://127.0.0.1:47990/?view=factory&factoryFixture=1`.

### 4.3 Playwright Capture Gotchas & Assembly Hygiene
- **Known DOM `data-testid` Quirk:** `AgenticIdeView.tsx:582` renders `data-testid="igentic-ide"` (typo in live code, NOT `"agentic-ide"`). Playwright wait selectors for Workflow 1 MUST target `[data-testid="igentic-ide"]`.
- **Chrome-Free 1080p/60fps Capture:** Launch pre-installed Python `playwright 1.65.2` (`/opt/ms-playwright/chromium-1255`) headless at `viewport={"width": 1920, "height": 1080}` (do NOT rely on host `DISPLAY=:99` which is `1280x1024`).
- **Factory BETA WebGL Gate (No-GPU VM):** Because this VM has no `/dev/dri` hardware GPU (Mesa software GL only), test `?view=factory&factoryFixture=1` with `--use-gl=angle --use-angle=swiftshader` first. If `[data-testid="factory-fallback"]` renders or frame capture drops below smooth playback, trigger the deterministic schematic + `dodaios --json brain status` fallback specified in `scene_20`.
- **Hybrid 2-vCPU Assembly Pipeline:** Render motion-graphic cards, `TourCard` layouts, `SpeedBadge`, `HighlightBar`, `CodePill`, and styled terminal sequences cleanly via headless Playwright PNG/video frames at low concurrency (`1`), then composite, speed-ramp (`setpts`), duck/loudnorm audio, and mux final `1920x1080` / `60fps` H.264 + AAC MP4 via `ffmpeg`.
- **Repository & CI Gate Hygiene:** Store **all** raw captures, intermediate frames, `.wav` stems, and rendered `.mp4` masters strictly outside tracked git paths (e.g., `/tmp/dodaios-video-build/` and the conversation artifact directory). Never commit media binaries or create tracked `video/`, `videos/`, `renders/`, `recordings/`, or `screenshots/` folders inside the worktree (`scripts/ci/check_repo_junk.py`, `.gitignore`).
