/**
 * Unified window activity & reduced-motion tracker for the Dodaios frontend.
 *
 * Tracks whether the user is actively viewing this window across Electron
 * (`window.dodaiosDesktop.onWindowActivity`), standard browser visibility
 * (`document.visibilitychange`), and window focus/blur (with a short grace
 * period on blur so brief focus flickers never stutter).
 *
 * Syncs `document.documentElement.dataset.windowPaused = "true"` whenever the
 * window is hidden, minimized, or unfocused past the grace window so CSS
 * animations pause cleanly at zero GPU cost without touching React state.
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
let desktopUnsubscribe: (() => void) | null = null;
const listeners = new Set<() => void>();

function syncDomAttribute(nextPaused: boolean): void {
  if (typeof document === "undefined" || !document.documentElement) return;
  if (nextPaused) {
    document.documentElement.dataset.windowPaused = "true";
  } else {
    delete document.documentElement.dataset.windowPaused;
  }
}

function recompute(): void {
  const nextPaused = docHidden || desktopInactive || blurPaused;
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

function handleDesktopActivity(payload: WindowActivityPayload): void {
  if (typeof payload === "boolean") {
    desktopInactive = !payload;
  } else if (payload && typeof payload === "object") {
    const minimizedOrHidden =
      payload.minimized === true ||
      payload.occluded === true ||
      payload.visible === false ||
      payload.active === false;
    if (minimizedOrHidden) {
      desktopInactive = true;
    } else if (payload.focused === false) {
      desktopInactive = false;
      handleBlur();
      return;
    } else {
      desktopInactive = false;
      clearBlurTimer();
      blurPaused = false;
    }
  }
  recompute();
}

function ensureInitialized(): void {
  if (initialized || typeof window === "undefined" || typeof document === "undefined") return;
  initialized = true;
  docHidden = document.hidden === true;
  paused = docHidden || desktopInactive || blurPaused;
  syncDomAttribute(paused);

  document.addEventListener("visibilitychange", handleVisibilityChange);
  window.addEventListener("focus", handleFocus);
  window.addEventListener("blur", handleBlur);
  window.addEventListener("pagehide", handlePageHide);
  window.addEventListener("pageshow", handlePageShow);

  const bridge = (window as Window & { dodaiosDesktop?: DodaiosDesktopBridge }).dodaiosDesktop;
  desktopUnsubscribe = bridge?.onWindowActivity?.(handleDesktopActivity) ?? null;
  // Sync initial Electron window state if the window started minimized/backgrounded.
  void bridge?.getWindowActivity?.().then(handleDesktopActivity).catch(() => undefined);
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
    window.removeEventListener("blur", handleBlur);
    window.removeEventListener("pagehide", handlePageHide);
    window.removeEventListener("pageshow", handlePageShow);
    desktopUnsubscribe?.();
    desktopUnsubscribe = null;
    initialized = false;
  }
  docHidden = typeof document !== "undefined" && document.hidden === true;
  desktopInactive = false;
  blurPaused = false;
  paused = docHidden;
  syncDomAttribute(paused);
  for (const listener of listeners) listener();
}
