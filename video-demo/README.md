# Dodaios Official Demo Video Pipeline

Reproducible, zero-API-capture-spend production pipeline for the `06:25` (`1920x1080`, `60.000 fps`, H.264 + AAC `-14.0 LUFS`) Dodaios Official Demo & Tutorial Video defined in [`storyboard.md`](storyboard.md).

## Architecture & Directory Hygiene

- **Tracked source files (inside `video-demo/`):**
  - `storyboard.md` — Master 6-chapter, 24-scene script, visual grammar, and audio specs
  - `audio-manifest.json` — Measured WAV durations, loudness metrics, and music/SFX registry
  - `motion/` — Offline HTML/CSS/SVG/JS templates using bundled `@fontsource` fonts (`Pixelify Sans`, `Inter Variable`, `JetBrains Mono`) and `assets/brand/dodaios-logo.svg`
  - `scripts/generate_music.py` — Synthesizes continuous dark-electronic underscore, 2s Signal Gold sting, and UI SFX
  - `scripts/generate_voiceover.py` — Synthesizes and masters `scene_01.wav`–`scene_23.wav` narration
  - `scripts/seed_demo_instance.py` — Seeds isolated zero-spend local Dodaios state under `/tmp/dodaios-video-demo/`
  - `scripts/demo_server.py` — Manages the headless local demo server (`127.0.0.1:47990`) and loopback `$0.00` SSE responder
  - `scripts/verify_demo_routes.py` — Verifies every storyboard route, selector, and Factory BETA WebGL readiness
  - `scripts/render_motion_clips.py` — Frame-steps motion graphics, terminals, and alpha overlays at `60.000 fps`
  - `scripts/capture_ui_clips.py` — Deterministic `60.000 fps` Retina live UI capture with cubic-Bezier camera zoom, rounded `12px` bezel framing, synthetic SVG pointer, and `#3D8BFF` click ripples
  - `scripts/assemble_video.py` — Broadcast FFmpeg compositor, `TourCard` 60/40 alpha mixer, sidechain-ducking audio engine, and two-pass EBU R128 `loudnorm` muxer
  - `run_pipeline.py` — Single reproducible CLI entrypoint
- **Untracked build & media outputs (NEVER committed to git):**
  - Intermediates: `/tmp/dodaios-video-build/` (`audio/`, `clips/motion/`, `clips/ui/`, `overlays/`, `route-checks/`, `assembly/`, `previews/`, `timeline-plan.json`)
  - Demo runtime state: `/tmp/dodaios-video-demo/`
  - Final master MP4 (gitignored via `*.mp4`): `video-demo/output/dodaios-official-demo.mp4`

## Prerequisites

1. **System media tools:** `ffmpeg`, `ffprobe`, `sox`, and `libportaudio2` (`sudo apt-get install -y ffmpeg sox libportaudio2`).
2. **Isolated Python environment (`/tmp/dodaios-demo-venv`):** Non-editable venv containing Dodaios base dependencies, `google-genai`, `playwright`, `numpy`, `scipy`, and `pillow`. Never run `pip install -e` from a worktree.
3. **Solo frontend bundle:** Build once before running capture stages:
   ```bash
   cd dodaios/ui/web/frontend && npm ci && npm run build
   ```
4. **Narration TTS key (Phase 3 only):** Export `GEMINI_API_KEY` when generating new voiceover WAVs. All Phase 4 seeding, route verification, live UI capture, motion rendering, and assembly run at **$0.00 API spend**.

## Running the Pipeline

### Dry-Run Validation (No Chromium / No Render)

Validate all scripts, FFmpeg filter support (`sidechaincompress`, `loudnorm`, `xfade`, `overlay`), manifests, and the 24-scene `timeline-plan.json`:

```bash
/tmp/dodaios-demo-venv/bin/python video-demo/run_pipeline.py --dry-run
```

### Full End-to-End Build

Runs `music -> tts -> seed -> verify-routes -> motion -> ui -> assemble -> verify` sequentially and writes `video-demo/output/dodaios-official-demo.mp4`:

```bash
/tmp/dodaios-demo-venv/bin/python video-demo/run_pipeline.py --stage all
```

### Run Any Single Stage

```bash
/tmp/dodaios-demo-venv/bin/python video-demo/run_pipeline.py --stage music
/tmp/dodaios-demo-venv/bin/python video-demo/run_pipeline.py --stage tts
/tmp/dodaios-demo-venv/bin/python video-demo/run_pipeline.py --stage seed
/tmp/dodaios-demo-venv/bin/python video-demo/run_pipeline.py --stage verify-routes
/tmp/dodaios-demo-venv/bin/python video-demo/run_pipeline.py --stage motion
/tmp/dodaios-demo-venv/bin/python video-demo/run_pipeline.py --stage ui
/tmp/dodaios-demo-venv/bin/python video-demo/run_pipeline.py --stage assemble
/tmp/dodaios-demo-venv/bin/python video-demo/run_pipeline.py --stage verify
```

### Rapid Single-Scene Tweak & Preview

Re-capture and preview one scene (writes `/tmp/dodaios-video-build/previews/scene_15.mp4` with matched audio):

```bash
/tmp/dodaios-demo-venv/bin/python video-demo/run_pipeline.py --stage ui --scene scene_15
/tmp/dodaios-demo-venv/bin/python video-demo/run_pipeline.py --stage assemble --scene scene_15
/tmp/dodaios-demo-venv/bin/python video-demo/run_pipeline.py --stage verify --scene scene_15
```

Or invoke any script directly for granular overrides:

```bash
/tmp/dodaios-demo-venv/bin/python video-demo/scripts/capture_ui_clips.py --only scene_06 scene_07 --auto-server
/tmp/dodaios-demo-venv/bin/python video-demo/scripts/assemble_video.py --scene scene_07
```

## Verification Checks

`--stage verify` confirms every broadcast requirement on the rendered MP4:
- `1920x1080`, `60.000 fps`, `h264` (`yuv420p`, High Profile, `+faststart`)
- `aac` `48000 Hz` stereo (`192k`), EBU R128 loudness (`-14.0 LUFS` target, `-1.0 dBTP` ceiling)
- Zero internal dead-air silences (`>= 0.35s` below `-55 dBFS`)
