# ADR-0048: Native In-App Browser via Thin Electron Shell (`BaseWindow` + `WebContentsView`)

- **Status:** Accepted
- **Date:** 2026-12-04

## Context

Dodaios's IDE Browser tab previously streamed headless Chromium pages as 1x DPR
JPEG-65 frames (`Page.startScreencast`) over stdout JSON and a FastAPI WebSocket
into an HTML `<canvas>` (`BrowserCanvas.tsx`). That architecture had four
structural limits that cannot be patched around inside a canvas stream:

1. **No text selection or drag interaction**: `BrowserCanvas` dispatched discrete
   `click`, `move`, and `wheel` events without `mousedown`/`mousemove`/`mouseup`
   drag streams, breaking text selection, drag-and-drop, and `mousedown`-driven
   buttons or menus.
2. **Blurry resolution**: `1.0x` DPR rendering compressed at JPEG quality 65
   inside a fixed `16/10` aspect box produced noticeably soft text on 125%–200%
   HiDPI displays.
3. **High latency and frame stutter**: every frame traversed Chromium GPU ->
   CPU readback -> JPEG encode -> base64 -> stdout pipe -> Python -> WebSocket
   -> `new Image()` decode -> 2D canvas draw.
4. **Missing browser ergonomics**: no native multi-tab strip, native spellcheck
   or right-click context menu, Find-in-Page, per-tab zoom, OAuth popups, or
   DevTools.

## Decision

1. **Thin Electron Desktop Shell (`dodaios/ui/electron_shell/`)**:
   - Introduce a small, zero-business-logic Electron host (`BaseWindow` +
     `WebContentsView`) that wraps Dodaios's existing Python/FastAPI backend
     and React/Vite frontend unchanged.
   - `DesktopApp.run_window_only` selects the Electron shell automatically when
     installed (controlled by `DODAIOS_DESKTOP_SHELL=auto|electron|pywebview`),
     falling back transparently to `pywebview` or headless browser UI when
     Electron is absent.
   - When `auto` falls back to `pywebview`, `dodaios/ui/electron_runtime.py`
     schedules a delayed off-boot-path background download of the official
     prebuilt Electron GitHub Release ZIP (`SHASUMS256.txt`-verified, extracted
     in pure Python with zero Node.js/npm requirement into
     `<data_dir>/desktop/electron/runtime/`). Inside `FallbackBrowserTab`,
     `NativeBrowserUpgradeBanner.tsx` shows live progress and a 1-click
     **Restart & switch** action (`POST /api/settings/restart-app`) once ready.
   - Native browser surfaces live as sibling `WebContentsView` children inside
     `BaseWindow.contentView`, each with:
     - Isolated persistent session partitions (`persist:dodaios-browser-*`),
     - Sanitized Chrome user agent and OAuth popup window handling,
     - Native multi-tab management, spellcheck, context menu, Find-in-Page,
       per-tab zoom, keyboard shortcuts, and detached DevTools,
     - DPI-accurate bounds synced from the React stage (`NativeElectronBrowser.tsx`)
       plus PNG snapshot capture whenever host modals or popovers occlude the
       browser rect (`useBrowserOcclusion`).
   - Python supervises the shell via an authenticated loopback HTTP control
     server (`X-Dodaios-Shell-Token`) and exposes an isolated loopback CDP
     endpoint (`127.0.0.1:<ephemeral>`, disabled when browser login lock is
     active) with `cdp_target_id` pinning so automated sessions never touch the
     Dodaios host UI view.

2. **Upgraded Remote / VPS / Fallback Stream Pipeline**:
   - Upgrade `BrowserCanvas`, `browserInput.ts`, `browserViewport.ts`,
     `useBrowserView.ts`, `society_browser_routes.py`, and `live_runner.py` so
     remote, headless VPS, and `pywebview` sessions also gain real
     `pointer_down` / `pointer_move` / `pointer_up` drag text selection,
     `Ctrl/Cmd+C` clipboard copy, monitor HiDPI `devicePixelRatio` scaling via
     CDP `Emulation.setDeviceMetricsOverride` on the active screencast session
     with immediate screencast refresh, and quality-92 screencasts.

## Consequences

- Desktop users on Windows, macOS, and Linux receive a native 60–120 Hz,
  monitor-DPI multi-tab Chromium in-app browser with full text selection,
  responsive controls, DevTools, Find-in-Page, and zoom.
- Base installs, headless servers, and environments without Electron continue
  to boot with zero new boot-path dependencies and benefit from the upgraded
  HiDPI + drag-selection fallback canvas.
- `dodaios.society` stays strictly decoupled from `dodaios.ui` via the
  callback seam (`LiveSessions.surface_cdp_resolver`).
