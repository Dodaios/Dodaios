/**
 * Strictly typed frontend client for Dodaios's thin Electron desktop shell
 * (`dodaios/ui/electron_shell/preload.js`).
 *
 * When Dodaios runs inside the Electron shell, `window.dodaiosBrowser` drives
 * native multi-tab Chromium `WebContentsView` surfaces directly inside the
 * desktop window at monitor DPI and 60-120 Hz. Outside the Electron shell
 * (plain browser, headless VPS, or pywebview fallback), `hasElectronBrowserBridge()`
 * returns `false` and the UI falls back cleanly.
 */
import { useEffect, useState, type RefObject } from "react";

export interface ElectronBrowserTab {
  id: string;
  url: string;
  title: string;
  favicon: string;
  isLoading: boolean;
}

export interface ElectronFindResult {
  activeMatchOrdinal: number;
  matches: number;
  finalUpdate: boolean;
}

export interface ElectronBrowserState {
  surfaceId: string;
  partition: string;
  visible: boolean;
  occluded: boolean;
  activeTabId: string | null;
  url: string;
  title: string;
  favicon: string;
  isLoading: boolean;
  canGoBack: boolean;
  canGoForward: boolean;
  zoomFactor: number;
  devToolsOpen: boolean;
  annotateMode?: boolean;
  annotationCount?: number;
  errorText: string;
  findResult: ElectronFindResult | null;
  cdpUrl: string;
  tabs: ElectronBrowserTab[];
}

export interface ElectronBrowserBounds {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface ElectronBrowserShortcut {
  surfaceId: string;
  action: "focus-address" | "find" | "toggle-annotate" | "attach-annotations";
}

export interface BrowserAnnotationRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface BrowserAnnotationViewport {
  width: number;
  height: number;
  scrollX: number;
  scrollY: number;
  dpr: number;
}

export interface BrowserAnnotationElementInfo {
  tagName: string;
  id?: string;
  className?: string;
  selector: string;
  dataTestId?: string;
  ariaLabel?: string;
  role?: string;
  text?: string;
  reactComponent?: string;
  sourceHint?: string;
  outerHtmlSnippet?: string;
  styles?: Record<string, string>;
}

export interface BrowserAnnotation {
  id: string;
  number: number;
  kind: "element" | "region";
  url: string;
  pageTitle?: string;
  comment: string;
  rect: BrowserAnnotationRect;
  pageRect: BrowserAnnotationRect;
  viewport: BrowserAnnotationViewport;
  element?: BrowserAnnotationElementInfo;
  regionElements?: BrowserAnnotationElementInfo[];
  createdAt: number;
}

export interface BrowserAnnotationDraft {
  mode: "new" | "edit";
  annotationId?: string;
  number?: number;
  kind: "element" | "region";
  url: string;
  pageTitle?: string;
  comment?: string;
  rect: BrowserAnnotationRect;
  pageRect: BrowserAnnotationRect;
  viewport: BrowserAnnotationViewport;
  element?: BrowserAnnotationElementInfo;
  regionElements?: BrowserAnnotationElementInfo[];
}

export interface ElectronBrowserAnnotationsEvent {
  surfaceId: string;
  tabId: string;
  annotateMode: boolean;
  annotations: BrowserAnnotation[];
  draft?: BrowserAnnotationDraft | null;
}

export interface ElectronAnnotationLabels {
  placeholder?: string;
  save?: string;
  cancel?: string;
  delete?: string;
  regionLabel?: string;
  hint?: string;
}

export interface ElectronBrowserCdpTarget {
  ok: boolean;
  surfaceId?: string;
  tabId?: string;
  url?: string;
  cdpUrl?: string;
  cdpTargetId?: string;
  partition?: string;
  reason?: string;
}

export interface ElectronBrowserBridge {
  ensureSurface: (
    surfaceId: string,
    options?: { partition?: string; url?: string },
  ) => Promise<ElectronBrowserState | null>;
  setBounds: (
    surfaceId: string,
    bounds: ElectronBrowserBounds,
    options?: { visible?: boolean; occluded?: boolean },
  ) => Promise<{ ok: boolean; reason?: string }>;
  setVisible: (surfaceId: string, visible: boolean) => Promise<{ ok: boolean }>;
  setOccluded: (surfaceId: string, occluded: boolean) => Promise<{ ok: boolean }>;
  hideAll?: () => Promise<{ ok: boolean }>;
  navigate: (
    surfaceId: string,
    url: string,
  ) => Promise<{ ok: boolean; state?: ElectronBrowserState | null; reason?: string }>;
  newTab: (
    surfaceId: string,
    url?: string,
  ) => Promise<{ ok: boolean; tabId?: string | null; state?: ElectronBrowserState | null }>;
  switchTab: (
    surfaceId: string,
    tabId: string,
  ) => Promise<{ ok: boolean; state?: ElectronBrowserState | null }>;
  closeTab: (
    surfaceId: string,
    tabId: string,
  ) => Promise<{ ok: boolean; state?: ElectronBrowserState | null }>;
  action: (
    surfaceId: string,
    op:
      | "back"
      | "forward"
      | "reload"
      | "stop"
      | "zoom"
      | "devtools"
      | "find"
      | "stop-find"
      | "focus",
    args?: Record<string, unknown>,
  ) => Promise<{ ok: boolean; zoomFactor?: number; devToolsOpen?: boolean }>;
  captureSnapshot: (surfaceId: string) => Promise<{ ok: boolean; dataUrl: string }>;
  setAnnotateMode?: (
    surfaceId: string,
    enabled: boolean,
    labels?: ElectronAnnotationLabels,
  ) => Promise<{ ok: boolean; annotateMode?: boolean; annotations?: BrowserAnnotation[] }>;
  syncAnnotations?: (
    surfaceId: string,
    annotations: BrowserAnnotation[],
  ) => Promise<{ ok: boolean; annotations?: BrowserAnnotation[] }>;
  focusAnnotation?: (
    surfaceId: string,
    annotationId: string,
  ) => Promise<{ ok: boolean }>;
  captureAnnotatedSnapshot?: (surfaceId: string) => Promise<{
    ok: boolean;
    dataUrl: string;
    annotations: BrowserAnnotation[];
    url: string;
    title: string;
  }>;
  getState: (surfaceId: string) => Promise<ElectronBrowserState | null>;
  getCdpTarget: (surfaceId: string) => Promise<ElectronBrowserCdpTarget>;
  destroySurface: (surfaceId: string) => Promise<{ ok: boolean }>;
  onState: (listener: (state: ElectronBrowserState) => void) => () => void;
  onShortcut: (listener: (payload: ElectronBrowserShortcut) => void) => () => void;
  onAnnotations?: (listener: (payload: ElectronBrowserAnnotationsEvent) => void) => () => void;
}

export interface ElectronWindowChromeSnapshot {
  ok?: boolean;
  frameless?: boolean;
  platform?: string;
  shell?: string;
  controls?: "leading" | "trailing" | "none" | string;
  maximized?: boolean;
}

export interface ElectronDesktopBridge {
  shell: "electron";
  startFileDrag: (filePath: string) => boolean;
  windowCommand: (
    action: "minimize" | "maximize" | "close",
    view?: string | null,
  ) => Promise<{ ok?: boolean; maximized?: boolean; reason?: string } | unknown>;
  getWindowChrome?: () => Promise<ElectronWindowChromeSnapshot>;
  onWindowChromeChange?: (listener: (chrome: ElectronWindowChromeSnapshot) => void) => () => void;
  setZoom: (factor: number, view?: string | null) => Promise<unknown>;
  openExternal: (url: string) => Promise<{ ok: boolean }>;
  /** The default browser's name, e.g. "Google Chrome"; "" when the system does not say. Newer shells only. */
  defaultBrowserName?: () => Promise<string>;
}

interface ElectronHostWindow {
  __DODAIOS_SHELL?: string;
  dodaiosBrowser?: ElectronBrowserBridge;
  dodaiosDesktop?: ElectronDesktopBridge;
}

function hostWindow(): ElectronHostWindow | null {
  if (typeof window === "undefined") return null;
  return window as unknown as ElectronHostWindow;
}

export function getElectronBrowserBridge(): ElectronBrowserBridge | null {
  const bridge = hostWindow()?.dodaiosBrowser;
  if (!bridge || typeof bridge.ensureSurface !== "function") return null;
  return bridge;
}

export function getElectronDesktopBridge(): ElectronDesktopBridge | null {
  const bridge = hostWindow()?.dodaiosDesktop;
  if (!bridge || bridge.shell !== "electron") return null;
  return bridge;
}

export function hasElectronBrowserBridge(): boolean {
  return getElectronBrowserBridge() !== null;
}

const DEFAULT_BROWSER_SURFACES = ["ide-browser"] as const;
const DETACHED_TOOL_VIEWS = new Set(["appshot-editor", "call-transcript", "canopy"]);

/**
 * Returns `false` for detached tool/solo windows (which share `preload.js`
 * with the main window but do not own the main window's embedded browser
 * surfaces).
 */
export function isMainDesktopWindow(): boolean {
  if (typeof window === "undefined") return false;
  try {
    const params = new URLSearchParams(window.location.search);
    if (params.get("solo") === "1") return false;
    const view = params.get("view");
    if (view && DETACHED_TOOL_VIEWS.has(view)) return false;
  } catch {
    // Non-standard location search string; fall back to treating as main window.
  }
  return true;
}

/**
 * Hide every native `WebContentsView` owned by the main desktop window without
 * destroying tabs or sessions. Used before document reloads and at app boot so
 * stale native views can never linger over loading screens or unrelated views,
 * even when running against an older live Electron shell process that predates
 * `hideAll`.
 */
export async function hideAllNativeBrowserSurfaces(
  extraSurfaceIds: readonly string[] = [],
): Promise<void> {
  if (!isMainDesktopWindow()) return;
  const bridge = getElectronBrowserBridge();
  if (!bridge) return;
  if (typeof bridge.hideAll === "function") {
    try {
      await bridge.hideAll();
      return;
    } catch {
      // Fall through to per-surface hide if the IPC handler is absent.
    }
  }
  const ids = new Set<string>([...DEFAULT_BROWSER_SURFACES, ...extraSurfaceIds]);
  await Promise.allSettled(
    Array.from(ids, (id) => bridge.setVisible(id, false)),
  );
}

const OCCLUDER_SELECTOR = [
  "[role='dialog']",
  "[role='alertdialog']",
  "[role='menu']",
  "[role='listbox']",
  "[data-combobox-panel]",
  "[data-radix-popper-content-wrapper]",
  "[data-hides-native-browser]",
].join(",");

function rectsOverlap(a: DOMRect, b: DOMRect): boolean {
  if (a.width <= 0 || a.height <= 0 || b.width <= 0 || b.height <= 0) return false;
  return a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
}

/**
 * Returns `true` whenever a host modal, command palette, or Radix popover
 * overlaps `stageRef`. Used to temporarily hide a native `WebContentsView`
 * behind a captured PNG snapshot so host overlays always stay clickable on top.
 */
export function useBrowserOcclusion(
  stageRef: RefObject<HTMLElement | null>,
  enabled: boolean,
): boolean {
  const [occluded, setOccluded] = useState(false);

  useEffect(() => {
    if (!enabled || typeof document === "undefined") {
      setOccluded(false);
      return undefined;
    }

    const check = () => {
      const stage = stageRef.current;
      if (!stage) {
        setOccluded((prev) => (prev ? false : prev));
        return;
      }
      // Query occluders before measuring `stage`: on ordinary chat/grid DOM
      // mutations with no open dialog or popover, this avoids a forced
      // synchronous layout reflow on every mutation batch.
      const candidates = document.querySelectorAll<HTMLElement>(OCCLUDER_SELECTOR);
      if (candidates.length === 0) {
        setOccluded((prev) => (prev ? false : prev));
        return;
      }
      const stageRect = stage.getBoundingClientRect();
      if (stageRect.width < 2 || stageRect.height < 2) {
        setOccluded((prev) => (prev ? false : prev));
        return;
      }
      let hit = false;
      for (const el of candidates) {
        if (stage.contains(el)) continue;
        if (el.hidden || el.getAttribute("aria-hidden") === "true") continue;
        const style = window.getComputedStyle(el);
        if (style.display === "none" || style.visibility === "hidden") {
          continue;
        }
        // Dialogs using `animate-in fade-in-0` report `opacity: 0` on the
        // insertion frame while animating to `1` purely in CSS (no further DOM
        // mutations). Only skip an `opacity: 0` node when it is not running an
        // animation.
        const isAnimating = Boolean(style.animationName && style.animationName !== "none");
        if (style.opacity === "0" && !isAnimating) {
          continue;
        }
        if (rectsOverlap(stageRect, el.getBoundingClientRect())) {
          hit = true;
          break;
        }
      }
      setOccluded((prev) => (prev === hit ? prev : hit));
    };

    const nodeTouchesOccluder = (node: Node): boolean => {
      if (!(node instanceof Element)) return false;
      if (node.matches(OCCLUDER_SELECTOR)) return true;
      return node.childElementCount > 0 && node.querySelector(OCCLUDER_SELECTOR) !== null;
    };

    const recordsTouchOccluder = (records: MutationRecord[]): boolean => {
      for (const record of records) {
        if (record.type === "childList") {
          for (const node of record.addedNodes) {
            if (nodeTouchesOccluder(node)) return true;
          }
          for (const node of record.removedNodes) {
            if (nodeTouchesOccluder(node)) return true;
          }
        } else if (record.type === "attributes") {
          const target = record.target;
          if (
            target instanceof Element &&
            (target.matches(OCCLUDER_SELECTOR) || target.closest(OCCLUDER_SELECTOR) !== null)
          ) {
            return true;
          }
        }
      }
      return false;
    };

    let rafId = 0;
    const scheduleCheck = () => {
      if (rafId !== 0) return;
      rafId = window.requestAnimationFrame(() => {
        rafId = 0;
        check();
      });
    };

    check();
    const observer = new MutationObserver((records) => {
      // Skip ordinary DOM/style/class mutations (sprites, streaming text,
      // terminal cursor updates) so `document.querySelectorAll` only runs when
      // a dialog/menu/popover actually enters, exits, or changes attributes.
      if (recordsTouchOccluder(records)) check();
    });
    observer.observe(document.body, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ["class", "style", "data-state", "aria-hidden", "open", "hidden"],
    });
    window.addEventListener("resize", scheduleCheck);
    document.addEventListener("animationend", scheduleCheck, true);
    document.addEventListener("transitionend", scheduleCheck, true);
    return () => {
      if (rafId !== 0) window.cancelAnimationFrame(rafId);
      observer.disconnect();
      window.removeEventListener("resize", scheduleCheck);
      document.removeEventListener("animationend", scheduleCheck, true);
      document.removeEventListener("transitionend", scheduleCheck, true);
    };
  }, [stageRef, enabled]);

  return occluded;
}
