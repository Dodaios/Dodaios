/**
 * Unified window activity & reduced-motion tracker for the Dodaios frontend.
 *
 * Tracks whether the user is actively viewing this window across Electron
 * (`window.dodaiosDesktop.onWindowActivity`), standard browser visibility
 * (`document.visibilitychange`), and window focus/blur (with a short grace
 * period on blur so brief focus flickers never stutter).
 *
 * Syncs `document.documentElement.dataset.windowPaused = "true"` whenever the
 * window is hidden, minimized, or unfocused past the grace window so
 * decorative CSS animations pause without touching React state. Visible progress
 * indicators can keep moving even when another window has focus.
 *
 * The Electron shell is the authority for that window. A click in the side
 * browser blurs this renderer without leaving the window, and Windows can
 * report `document.hidden` while the window is still on screen. Either signal
 * used to freeze loading spinners until another click. They do not pause
 * animations while the shell says the window is visible and focused.
 */
import { useEffect, useState, useSyncExternalStore } from "react";

export type WindowActivityPayload =
  | boolean
  | {
      active?: boolean;
      visible?: boolean;
      focused?: boolean;
      minimized?: boolean;
      occluded?: boolean;
    };

interface DodaiosDesktopBridge {
  getWindowActivity?: () => Promise<WindowActivityPayload>;
  onWindowActivity?: (listener: (payload: WindowActivityPayload) => void) => () => void;
}

const BLUR_PAUSE_DELAY_MS = 2_000;

let initialized = false;
let docHidden = false;
let desktopInactive = false;
let blurPaused = false;
let blurTimer: ReturnType<typeof setTimeout> | null = null;
let paused = false;
let hasDesktopBridge = false;
let desktopSnapshot: {
  visible: boolean;
  focused: boolean;
  minimized: boolean;
  occluded: boolean;
} | null = null;
let desktopUnsubscribe: (() => void) | null = null;
const listeners = new Set<() => void>();

function currentVisibility(): boolean {
  return desktopSnapshot?.visible ?? !docHidden;
}

function syncDomAttribute(nextPaused: boolean): void {
  if (typeof document === "undefined" || !document.documentElement) return;
  if (nextPaused) {
    document.documentElement.dataset.windowPaused = "true";
  } else {
    delete document.documentElement.dataset.windowPaused;
  }
}

function desktopKeepsAnimations(): boolean {
  return (
    desktopSnapshot !== null &&
    desktopSnapshot.visible &&
    desktopSnapshot.focused &&
    !desktopSnapshot.minimized &&
    !desktopSnapshot.occluded
  );
}

function windowStillOnScreen(): boolean {
  return (
    hasDesktopBridge &&
    desktopSnapshot !== null &&
    desktopSnapshot.visible &&
    !desktopSnapshot.minimized &&
    !desktopSnapshot.occluded
  );
}

function recompute(): void {
  // A visible Electron window ignores a stuck `document.hidden`. Unfocused
  // still pauses after the blur grace. A renderer blur from the side browser
  // never reaches this path: the shell did not report the window unfocused.
  let nextPaused: boolean;
  if (desktopKeepsAnimations()) {
    nextPaused = false;
  } else if (windowStillOnScreen()) {
    nextPaused = blurPaused;
  } else {
    nextPaused = docHidden || desktopInactive || blurPaused;
  }
  // Blur -> minimize -> show inactive can change visibility without changing paused.
  document.documentElement.toggleAttribute("data-window-visible", currentVisibility());
  if (nextPaused === paused) return;
  paused = nextPaused;
  syncDomAttribute(paused);
  for (const listener of listeners) listener();
}

function clearBlurTimer(): void {
  if (blurTimer !== null) {
    clearTimeout(blurTimer);
    blurTimer = null;
  }
}

function handleVisibilityChange(): void {
  docHidden = typeof document !== "undefined" && document.hidden === true;
  if (!docHidden) {
    clearBlurTimer();
    blurPaused = false;
  }
  recompute();
}

function handleFocus(): void {
  clearBlurTimer();
  blurPaused = false;
  docHidden = typeof document !== "undefined" && document.hidden === true;
  recompute();
}

function handleBlur(): void {
  clearBlurTimer();
  if (typeof window === "undefined") return;
  blurTimer = setTimeout(() => {
    blurTimer = null;
    blurPaused = true;
    recompute();
  }, BLUR_PAUSE_DELAY_MS);
}

function handleDomBlur(): void {
  // The shell reports real window focus. This renderer's blur also fires
  // when the person clicks the side browser, which must keep spinners turning.
  if (hasDesktopBridge) return;
  handleBlur();
}

function handlePageHide(): void {
  docHidden = true;
  recompute();
}

function handlePageShow(): void {
  clearBlurTimer();
  blurPaused = false;
  docHidden = typeof document !== "undefined" && document.hidden === true;
  recompute();
}

function rememberDesktop(payload: WindowActivityPayload): void {
  if (typeof payload === "boolean") {
    desktopSnapshot = {
      visible: payload,
      focused: payload,
      minimized: !payload,
      occluded: false,
    };
    desktopInactive = !payload;
    if (payload) {
      clearBlurTimer();
      blurPaused = false;
    }
    return;
  }
  if (!payload || typeof payload !== "object") return;
  const minimized = payload.minimized === true;
  const occluded = payload.occluded === true;
  const hidden =
    payload.visible === false || payload.active === false || minimized || occluded;
  const visible = !hidden;
  const focused = visible && payload.focused !== false && payload.active !== false;
  desktopSnapshot = { visible, focused, minimized, occluded };
  if (hidden) {
    desktopInactive = true;
    return;
  }
  desktopInactive = false;
  if (payload.focused === false) {
    handleBlur();
    return;
  }
  clearBlurTimer();
  blurPaused = false;
}

function handleDesktopActivity(payload: WindowActivityPayload): void {
  rememberDesktop(payload);
  recompute();
}

function ensureInitialized(): void {
  if (initialized || typeof window === "undefined" || typeof document === "undefined") return;
  initialized = true;
  docHidden = document.hidden === true;
  recompute();

  document.addEventListener("visibilitychange", handleVisibilityChange);
  window.addEventListener("focus", handleFocus);
  window.addEventListener("blur", handleDomBlur);
  window.addEventListener("pagehide", handlePageHide);
  window.addEventListener("pageshow", handlePageShow);

  const bridge = (window as Window & { dodaiosDesktop?: DodaiosDesktopBridge }).dodaiosDesktop;
  hasDesktopBridge = Boolean(
    bridge &&
      (typeof bridge.onWindowActivity === "function" ||
        typeof bridge.getWindowActivity === "function"),
  );
  desktopUnsubscribe = bridge?.onWindowActivity?.(handleDesktopActivity) ?? null;
  // Sync initial Electron window state if the window started minimized/backgrounded.
  void bridge?.getWindowActivity?.().then(handleDesktopActivity).catch(() => undefined);
}

/** Progress remains visible when another window has keyboard focus. */
export function isWindowVisible(): boolean {
  ensureInitialized();
  return currentVisibility();
}

/** True while the window is hidden, minimized, occluded, or unfocused-idle. */
export function isWindowPaused(): boolean {
  ensureInitialized();
  return paused;
}

/** True while the user is actively viewing this window. */
export function isWindowActive(): boolean {
  return !isWindowPaused();
}

/** Subscribe to transitions between active and paused window states. */
export function subscribeWindowActivity(listener: () => void): () => void {
  ensureInitialized();
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** React hook returning `true` while the window is active (visible and not paused). */
export function useWindowActive(): boolean {
  return useSyncExternalStore(subscribeWindowActivity, isWindowActive, () => true);
}

/**
 * Native `prefers-reduced-motion: reduce` hook without pulling in `framer-motion`.
 */
export function usePrefersReducedMotion(): boolean {
  const [reduced, setReduced] = useState<boolean>(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return false;
    return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  });

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const query = window.matchMedia("(prefers-reduced-motion: reduce)");
    setReduced(query.matches);
    const onChange = (event: MediaQueryListEvent) => setReduced(event.matches);
    if (typeof query.addEventListener === "function") {
      query.addEventListener("change", onChange);
      return () => query.removeEventListener("change", onChange);
    }
    if (typeof query.addListener === "function") {
      query.addListener(onChange);
      return () => query.removeListener(onChange);
    }
    return undefined;
  }, []);

  return reduced;
}

/** Reset internal state between unit tests. */
export function resetWindowActivityForTests(): void {
  clearBlurTimer();
  if (initialized && typeof window !== "undefined" && typeof document !== "undefined") {
    document.removeEventListener("visibilitychange", handleVisibilityChange);
    window.removeEventListener("focus", handleFocus);
    window.removeEventListener("blur", handleDomBlur);
    window.removeEventListener("pagehide", handlePageHide);
    window.removeEventListener("pageshow", handlePageShow);
    desktopUnsubscribe?.();
    desktopUnsubscribe = null;
    initialized = false;
  }
  docHidden = typeof document !== "undefined" && document.hidden === true;
  desktopInactive = false;
  blurPaused = false;
  hasDesktopBridge = false;
  desktopSnapshot = null;
  paused = docHidden;
  if (typeof document !== "undefined") document.documentElement.removeAttribute("data-window-visible");
  syncDomAttribute(paused);
  for (const listener of listeners) listener();
}
