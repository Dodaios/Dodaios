/**
 * Ctrl + `+` / `-` / `0` (or whatever chords are set under Settings →
 * Keyboard shortcuts) zoom the whole app window, the way they zoom a browser.
 * So does Ctrl + mouse wheel, or pressing the wheel and turning it (see
 * `lib/appZoomWheel.ts`).
 *
 * ## Real window zoom, not CSS
 *
 * The level is handed to the desktop shell, which sets the WebView engine's own
 * page zoom: the Electron shell straight through its preload bridge, the
 * pywebview shell through `/api/window/zoom` (see `dodaios/ui/window_zoom.py`).
 * CSS `zoom` on the page would be the easy route and the wrong one: it scales
 * `100vh` layouts past the window edge and misplaces popovers. The engine zoom
 * shrinks the CSS viewport instead, so every layout simply reflows.
 *
 * The page is the only thing that zooms the window. The Electron shell's menu
 * carries no zoom entries (`electron_shell/app_menu.js`): with them, the keys
 * zoomed in Electron's own steps whenever this hook left them alone, while the
 * wheel, which Electron never zooms by itself, did nothing.
 *
 * ## Where it does nothing on purpose
 *
 * * A browser tab: the browser already zooms with these keys, persistently and
 *   per site. The keys are left to it.
 * * A desktop shell whose engine cannot zoom (the Qt backend): the shell says
 *   so, and the keys are left alone from then on, so the chord never looks
 *   swallowed. Only that answer gives up. A request that merely failed (the
 *   backend busy at start-up, a dropped connection) is tried again, and the
 *   keys and the wheel stay the app's.
 * * A focused terminal pane of the Agentic IDE: there Ctrl + `+` / `-` makes
 *   the terminal text bigger, the way every terminal does. That bridge sits on
 *   `window` in the capture phase and stops the event before it reaches this
 *   one, which is registered on `document` for exactly that ordering.
 * * While a shortcut recorder is capturing keys.
 */
import { useEffect } from "react";
import { create } from "zustand";

import { hasEmbeddedDesktopBridge } from "@/lib/embeddedDesktop";
import { appZoomIntentFor, nextAppZoom, type AppZoomIntent } from "@/lib/appZoom";
import { installAppZoomWheel } from "@/lib/appZoomWheel";
import { armZoomTransition, installZoomTransition } from "@/lib/zoomTransition";
import { followScreenZoom, useAppZoomSettings } from "@/store/appZoomSettings";
import { useEventStore } from "@/store/events";
import { windowIdentity } from "@/lib/sectionWindows";

/** Whether this window's engine zooms: unknown until the first answer. */
export type AppZoomSupport = "unknown" | "native" | "browser" | "unsupported";

export const useAppZoomSupport = create<{ support: AppZoomSupport }>(() => ({
  support: "unknown",
}));

/**
 * The Chrome-style bubble that names the new level after a zoom step. `seq`
 * changes on every step so the bubble restarts its hide timer.
 */
export const useZoomIndicator = create<{ open: boolean; seq: number }>(() => ({
  open: false,
  seq: 0,
}));

export function showZoomIndicator(): void {
  useZoomIndicator.setState((s) => ({ open: true, seq: s.seq + 1 }));
}

export function hideZoomIndicator(): void {
  useZoomIndicator.setState({ open: false });
}

/** One step up or down the ladder from a key or the wheel, with the size bubble. */
function stepAppZoom(intent: AppZoomIntent): void {
  const { level: current, start, setLevel } = useAppZoomSettings.getState();
  const next = nextAppZoom(current, intent, start);
  if (next !== current) setLevel(next);
  // Shown even at the ends of the range, like Chrome: the bubble is how the
  // user learns that 300 % is as far as it goes.
  showZoomIndicator();
}

function windowView(): string | null {
  const { solo, activeSection } = useEventStore.getState();
  return solo ? windowIdentity(window.location.search, activeSection) : null;
}

/** Answers after which this shell will never zoom the window. */
const FINAL_REASONS = new Set(["zoom_unsupported", "no_desktop_shell"]);

/** A request that failed for any other reason is tried again this much later... */
export const APP_ZOOM_RETRY_MS = 750;
/** ...at most this many times in a row; the next step the user takes tries again anyway. */
const APP_ZOOM_MAX_RETRIES = 4;

interface ZoomAnswer {
  ok?: boolean;
  reason?: string;
}

type ElectronSetZoom = (factor: number) => Promise<ZoomAnswer | null | undefined>;

/** The Electron preload's zoom call, or null in any other shell. */
function electronSetZoom(): ElectronSetZoom | null {
  const desktop = (window as unknown as { dodaiosDesktop?: { setZoom?: unknown } }).dodaiosDesktop;
  return typeof desktop?.setZoom === "function" ? (desktop.setZoom as ElectronSetZoom) : null;
}

/**
 * Ask the shell for `level`. Electron zooms the asking window over its own
 * bridge, with no round trip through the backend; pywebview has no such
 * bridge and is reached through the backend.
 */
async function requestWindowZoom(level: number): Promise<ZoomAnswer | null> {
  const setZoom = electronSetZoom();
  if (setZoom) return (await setZoom(level)) ?? null;
  const res = await fetch("/api/window/zoom", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ factor: level, view: windowView() }),
  });
  if (!res.ok) return { ok: false, reason: `http_${res.status}` };
  return (await res.json()) as ZoomAnswer | null;
}

/**
 * One request in flight at a time, and only the newest level waits behind it.
 * A held-down key repeats faster than the shell answers; firing a request per
 * repeat let them overtake each other, and the window visibly stepped back
 * and forth on its way to the level the user asked for.
 */
let inFlight = false;
let queued: number | null = null;
let applied: number | null = null;
let wanted: number | null = null;
let retries = 0;
let retryTimer: ReturnType<typeof setTimeout> | null = null;

/** Forget what this window applied — for tests, which share the module. */
export function resetAppZoomApplyState(): void {
  inFlight = false;
  queued = null;
  applied = null;
  wanted = null;
  retries = 0;
  if (retryTimer !== null) clearTimeout(retryTimer);
  retryTimer = null;
}

/** A level the user (or a start-up) asked for: a fresh request, with fresh retries. */
function requestAppZoom(level: number): void {
  retries = 0;
  void applyWindowZoom(level);
}

async function applyWindowZoom(level: number): Promise<void> {
  wanted = level;
  if (inFlight) {
    queued = level;
    return;
  }
  inFlight = true;
  try {
    await sendWindowZoom(level);
  } finally {
    inFlight = false;
    const next = queued;
    queued = null;
    if (next !== null && next !== applied) void applyWindowZoom(next);
  }
}

function retryLater(): void {
  if (retryTimer !== null || retries >= APP_ZOOM_MAX_RETRIES) return;
  retries += 1;
  retryTimer = setTimeout(() => {
    retryTimer = null;
    if (wanted !== null && wanted !== applied) void applyWindowZoom(wanted);
  }, APP_ZOOM_RETRY_MS);
}

async function sendWindowZoom(level: number): Promise<void> {
  // The engine's resize is the cue for the glide (lib/zoomTransition); the
  // first apply at start-up has nothing to glide from.
  if (applied !== null && applied !== level) armZoomTransition();
  let answer: ZoomAnswer | null = null;
  try {
    answer = await requestWindowZoom(level);
  } catch (error: unknown) {
    console.warn("Window zoom failed", error);
  }
  if (answer?.ok) {
    applied = level;
    retries = 0;
    useAppZoomSupport.setState({ support: "native" });
    return;
  }
  const reason = answer?.reason ?? "no_answer";
  // A "cannot" from an engine that zoomed before is a hiccup, not a verdict.
  if (FINAL_REASONS.has(reason) && useAppZoomSupport.getState().support !== "native") {
    useAppZoomSupport.setState({ support: "unsupported" });
    console.warn("Window zoom unavailable:", reason);
    return;
  }
  console.warn("Window zoom did not apply yet:", reason);
  retryLater();
}

export function useAppZoom(): void {
  const enabled = useAppZoomSettings((s) => s.enabled);
  const bindings = useAppZoomSettings((s) => s.bindings);
  const level = useAppZoomSettings((s) => s.level);
  const embedded = hasEmbeddedDesktopBridge();

  useEffect(() => {
    if (!embedded) useAppZoomSupport.setState({ support: "browser" });
  }, [embedded]);

  useEffect(() => (embedded ? installZoomTransition(window) : undefined), [embedded]);

  // A window that moves to a screen of another size is resized there. Only in
  // Electron, where the zoom is known to leave the screen's size alone; the
  // other shells take the new screen over at the next start.
  useEffect(() => {
    if (!embedded || !electronSetZoom()) return;
    window.addEventListener("resize", followScreenZoom);
    return () => window.removeEventListener("resize", followScreenZoom);
  }, [embedded]);

  // Apply the level to THIS window — on start (the window opens at 100 %), on
  // every step, and when another window changed it through storage.
  useEffect(() => {
    if (!embedded) return;
    requestAppZoom(level);
  }, [embedded, level]);

  useEffect(() => {
    if (!embedded || !enabled) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (useAppZoomSupport.getState().support === "unsupported") return;
      if (document.querySelector('[data-keybind-recording="true"]')) return;
      const intent = appZoomIntentFor(event, bindings);
      if (intent === null) return;
      // Also stops the WebView's own accelerator, which is on in debug builds.
      // Not stopped from propagating: the key tester on the Keyboard shortcuts
      // page listens further down and names what the chord did.
      event.preventDefault();
      stepAppZoom(intent);
    };
    document.addEventListener("keydown", onKeyDown, true);
    return () => document.removeEventListener("keydown", onKeyDown, true);
  }, [embedded, enabled, bindings]);

  // Ctrl + wheel, and wheel press + wheel. Installed whether zoom is on or
  // off: switched off, the gesture must not fall through to the engine's own
  // zoom either.
  useEffect(() => {
    if (!embedded) return;
    return installAppZoomWheel(window, {
      claims: () => useAppZoomSupport.getState().support !== "unsupported",
      enabled: () => useAppZoomSettings.getState().enabled,
      level: () => useAppZoomSettings.getState().level,
      apply: stepAppZoom,
      cancelPress: /Windows/i.test(navigator.userAgent),
    });
  }, [embedded]);
}
