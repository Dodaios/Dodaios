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

export interface ElectronBrowserAnnotationsEvent {
  surfaceId: string;
  tabId: string;
  annotateMode: boolean;
  annotations: BrowserAnnotation[];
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

export interface ElectronDesktopBridge {
  shell: "electron";
  startFileDrag: (filePath: string) => boolean;
  windowCommand: (action: "minimize" | "maximize" | "close", view?: string | null) => Promise<unknown>;
  setZoom: (factor: number, view?: string | null) => Promise<unknown>;
  openExternal: (url: string) => Promise<{ ok: boolean }>;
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

const OCCLUDER_SELECTOR = [
  "[role='dialog']",
  "[role='alertdialog']",
  "[role='menu']",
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
        setOccluded(false);
        return;
      }
      const stageRect = stage.getBoundingClientRect();
      if (stageRect.width < 2 || stageRect.height < 2) {
        setOccluded(false);
        return;
      }
      const candidates = document.querySelectorAll<HTMLElement>(OCCLUDER_SELECTOR);
      let hit = false;
      for (const el of candidates) {
        if (stage.contains(el)) continue;
        if (el.getAttribute("aria-hidden") === "true") continue;
        const style = window.getComputedStyle(el);
        if (style.display === "none" || style.visibility === "hidden" || style.opacity === "0") {
          continue;
        }
        if (rectsOverlap(stageRect, el.getBoundingClientRect())) {
          hit = true;
          break;
        }
      }
      setOccluded((prev) => (prev === hit ? prev : hit));
    };

    check();
    const observer = new MutationObserver(check);
    observer.observe(document.body, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ["class", "style", "data-state", "aria-hidden", "open"],
    });
    window.addEventListener("resize", check);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", check);
    };
  }, [stageRef, enabled]);

  return occluded;
}
