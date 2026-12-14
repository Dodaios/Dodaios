/**
 * Unified window activity & reduced-motion tracker for the Dodaios frontend.
 *
 * Tracks whether the user is actively viewing this window across Electron
 * (`window.dodaiosDesktop.onWindowActivity`), standard browser visibility
 * (`document.visibilitychange`), and window focus/blur (with a short grace
 * period on blur so brief focus flickers never stutter).
 *
 * Decorative effects can rest on blur. Content in a second visible window
 * must keep updating even if another window has the keyboard focus.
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
let pageHidden = false;
let visible = true;
let activityRevision = 0;
let blurPaused = false;
let blurTimer: ReturnType<typeof setTimeout> | null = null;
let paused = false;
let desktopUnsubscribe: (() => void) | null = null;
const listeners = new Set<() => void>();
const visibilityListeners = new Set<() => void>();

function syncDomAttribute(nextPaused: boolean): void {
  if (typeof document === "undefined" || !document.documentElement) return;
  document.documentElement.toggleAttribute("data-window-hidden", !visible);
  if (nextPaused) {
    document.documentElement.dataset.windowPaused = "true";
  } else {
    delete document.documentElement.dataset.windowPaused;
  }
}

function recompute(): void {
  const nextVisible = !pageHidden && !docHidden && !desktopInactive;
  const nextPaused = !nextVisible || blurPaused;
  const visibilityChanged = visible !== nextVisible;
  const pauseChanged = paused !== nextPaused;
  if (!visibilityChanged && !pauseChanged) return;
  visible = nextVisible;
  paused = nextPaused;
  syncDomAttribute(paused);
  if (pauseChanged) for (const listener of listeners) listener();
  if (visibilityChanged) for (const listener of visibilityListeners) listener();
}

function clearBlurTimer(): void {
  if (blurTimer !== null) {
    clearTimeout(blurTimer);
    blurTimer = null;
  }
}

function handleVisibilityChange(): void {
  docHidden = document.hidden === true && !document.hasFocus?.();
  if (!docHidden) {
    clearBlurTimer();
    blurPaused = false;
    if (desktopInactive) readDesktopActivity();
  }
  recompute();
}

function handleFocus(): void {
  ++activityRevision;
  clearBlurTimer();
  blurPaused = false;
  docHidden = document.hidden === true && !document.hasFocus?.();
  if (desktopInactive) readDesktopActivity();
  recompute();
}

function handleBlur(): void {
  ++activityRevision;
  clearBlurTimer();
  if (typeof window === "undefined") return;
  blurTimer = setTimeout(() => {
    blurTimer = null;
    if (document.hasFocus?.()) return;
    blurPaused = true;
    recompute();
  }, BLUR_PAUSE_DELAY_MS);
}

function handlePageHide(): void {
  pageHidden = true;
  recompute();
}

function handlePageShow(): void {
  pageHidden = false;
  handleVisibilityChange();
}

function handleDesktopActivity(payload: WindowActivityPayload): void {
  ++activityRevision;
  if (typeof payload === "boolean") {
    desktopInactive = !payload;
    if (payload) {
      blurPaused = false;
      clearBlurTimer();
    }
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
    } else {
      desktopInactive = false;
      clearBlurTimer();
      blurPaused = false;
    }
  }
  docHidden = document.hidden === true && !document.hasFocus?.();
  recompute();
}

function readDesktopActivity(): void {
  const bridge = (window as Window & { dodaiosDesktop?: DodaiosDesktopBridge }).dodaiosDesktop;
  const revision = ++activityRevision;
  // An IPC snapshot can arrive after a newer restore/focus notification.
  void bridge?.getWindowActivity?.().then((state) => {
    if (revision === activityRevision) handleDesktopActivity(state);
  }).catch(() => { /* Visibility events still work without the optional desktop bridge. */ });
}

function ensureInitialized(): void {
  if (initialized || typeof window === "undefined" || typeof document === "undefined") return;
  initialized = true;
  docHidden = document.hidden === true && !document.hasFocus?.();
  recompute();

  document.addEventListener("visibilitychange", handleVisibilityChange);
  window.addEventListener("focus", handleFocus);
  window.addEventListener("blur", handleBlur);
  window.addEventListener("pagehide", handlePageHide);
  window.addEventListener("pageshow", handlePageShow);

  const bridge = (window as Window & { dodaiosDesktop?: DodaiosDesktopBridge }).dodaiosDesktop;
  desktopUnsubscribe = bridge?.onWindowActivity?.(handleDesktopActivity) ?? null;
  // Sync initial Electron window state if the window started minimized/backgrounded.
  readDesktopActivity();
}

/** For content refreshes, including a visible window beside another app. */
export function isWindowVisible(): boolean {
  ensureInitialized();
  if (typeof document === "undefined") return true;
  // Some embedded browsers miss visibilitychange or report hidden while focused.
  return !pageHidden && !desktopInactive && (document.hidden !== true || document.hasFocus?.() === true);
}

export function subscribeWindowVisibility(listener: () => void): () => void {
  ensureInitialized();
  visibilityListeners.add(listener);
  return () => { visibilityListeners.delete(listener); };
}

/** True while the window is hidden, minimized, occluded, or unfocused-idle. */
export function isWindowPaused(): boolean {
  ensureInitialized();
  // A missed visibilitychange must not keep an otherwise active window asleep.
  if (docHidden && isWindowVisible()) return blurPaused;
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
  ++activityRevision;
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
  pageHidden = false;
  visible = !docHidden;
  blurPaused = false;
  paused = docHidden;
  syncDomAttribute(paused);
  for (const listener of listeners) listener();
}
