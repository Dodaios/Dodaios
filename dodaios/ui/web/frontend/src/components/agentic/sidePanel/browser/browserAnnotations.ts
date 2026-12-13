import { create } from "zustand";
import type {
  BrowserAnnotation,
  BrowserAnnotationElementInfo,
} from "@/lib/electronBrowser";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeThreadsStore } from "@/store/ideThreads";

/**
 * Staged visual annotations captured from the Agentic IDE's in-app browser,
 * waiting to travel with the next message in a coding-agent composer.
 *
 * Each bundle carries the page URL, viewport metadata, and 1..N numbered
 * element/region comments, plus an optional annotated PNG screenshot that is
 * automatically fed into the composer's existing `useChatAttachments` pipeline
 * so every coding-agent runner receives both visual and DOM-level context.
 */

export interface BrowserAnnotationBundle {
  id: string;
  url: string;
  pageTitle?: string;
  annotations: BrowserAnnotation[];
  screenshotDataUrl?: string;
  /** Filename under which `screenshotDataUrl` is staged in `useChatAttachments`. */
  screenshotFilename?: string;
  createdAt: number;
}

export interface PendingBrowserScreenshot {
  id: string;
  dataUrl: string;
  filename: string;
  /** When true, replaces any existing attachment with the same filename instead of duplicating. */
  replace?: boolean;
}

export const NO_BROWSER_ANNOTATIONS: readonly BrowserAnnotationBundle[] = [];
export const NO_PENDING_SCREENSHOTS: readonly PendingBrowserScreenshot[] = [];

let nextBundleSeq = 1;
function newBundleId(): string {
  return `ba-${Date.now().toString(36)}-${(nextBundleSeq++).toString(36)}`;
}

/** Last focused `ThreadComposer` key so split-column composers can be targeted cleanly. */
let lastFocusedThreadKey: string | null = null;

export function rememberFocusedThreadComposer(threadKey: string): void {
  if (threadKey) lastFocusedThreadKey = threadKey;
}

/**
 * Resolve the currently active IDE thread composer key (`sessionId` or `draft:<projectId>`).
 * Returns `null` only when no project or thread is open at all.
 */
export function resolveActiveComposerTarget(): string | null {
  const { selection } = useIdeThreadsStore.getState();
  if (selection.sessionId) return selection.sessionId;
  if (selection.projectId && !selection.team) return `draft:${selection.projectId}`;
  if (lastFocusedThreadKey) return lastFocusedThreadKey;
  const { projects, activeWorkspaceId } = useIdeProjectsStore.getState();
  const visible = projects.filter((p) => !p.archived && !p.scratch);
  const fallback =
    visible.find((p) => p.workspaces.some((w) => w.id === activeWorkspaceId)) ?? visible[0] ?? null;
  return fallback ? `draft:${fallback.id}` : null;
}

/** Convert a `data:image/png;base64,...` string into a `File` without network fetch. */
export function dataUrlToPngFile(dataUrl: string, filename: string): File | null {
  const match = /^data:([^;]+);base64,(.+)$/i.exec(dataUrl.trim());
  if (!match) return null;
  const mime = match[1] || "image/png";
  const b64 = match[2];
  try {
    const binary = atob(b64);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) {
      bytes[i] = binary.charCodeAt(i);
    }
    return new File([bytes], filename, { type: mime });
  } catch {
    return null;
  }
}

/** Short display label for a page URL (e.g. `localhost:5173/dashboard`). */
export function shortBrowserPageLabel(rawUrl: string): string {
  if (!rawUrl) return "Browser";
  try {
    const parsed = new URL(rawUrl);
    const path = parsed.pathname && parsed.pathname !== "/" ? parsed.pathname : "";
    return `${parsed.host}${path}`;
  } catch {
    return rawUrl;
  }
}

/** Short human-readable label for an annotated element or region. */
export function shortAnnotationTarget(annotation: BrowserAnnotation): string {
  const el = annotation.element;
  if (!el) {
    return `Region ${Math.round(annotation.rect.width)}×${Math.round(annotation.rect.height)}`;
  }
  if (el.reactComponent) {
    const leaf = el.reactComponent.split(" > ").pop();
    return `${leaf} <${el.tagName}>`;
  }
  if (el.dataTestId) return `<${el.tagName} data-testid="${el.dataTestId}">`;
  if (el.id) return `<${el.tagName}#${el.id}>`;
  if (el.className) {
    const first = el.className.split(" ")[0];
    return `<${el.tagName}.${first}>`;
  }
  return `<${el.tagName}>`;
}

function summarizeElementLine(el: BrowserAnnotationElementInfo): string {
  const parts: string[] = [];
  if (el.selector) parts.push(`\`${el.selector}\``);
  else parts.push(`<${el.tagName}>`);
  if (el.reactComponent) parts.push(`(${el.reactComponent})`);
  if (el.text) {
    const snippet = el.text.length > 70 ? `${el.text.slice(0, 70)}…` : el.text;
    parts.push(`"${snippet}"`);
  }
  return parts.join(" ");
}

function formatStylesLine(styles?: Record<string, string>): string {
  if (!styles) return "";
  const entries = Object.entries(styles).filter(
    ([, val]) => Boolean(val) && val !== "none" && val !== "normal" && val !== "0px" && val !== "rgba(0, 0, 0, 0)",
  );
  if (entries.length === 0) return "";
  return entries.map(([k, v]) => `${k}: ${v}`).join("; ");
}

/**
 * Format staged browser annotation bundles into a structured Markdown context
 * block that any coding agent can read unambiguously alongside the attached
 * annotated screenshot.
 */
export function formatBrowserAnnotationsForPrompt(
  bundles: readonly BrowserAnnotationBundle[],
  userText: string,
): string {
  const body = userText.trim();
  const nonEmpty = bundles.filter((b) => b.annotations.length > 0);
  if (nonEmpty.length === 0) return body;

  const sections = nonEmpty.map((bundle) => {
    const lines: string[] = ["[In-App Browser Annotations]"];
    const titleSuffix = bundle.pageTitle ? ` ("${bundle.pageTitle}")` : "";
    lines.push(`Page: ${bundle.url || "unknown"}${titleSuffix}`);
    const firstVp = bundle.annotations[0]?.viewport;
    if (firstVp && firstVp.width > 0 && firstVp.height > 0) {
      lines.push(
        `Viewport: ${firstVp.width}×${firstVp.height} (scroll ${firstVp.scrollX}, ${firstVp.scrollY}; dpr ${firstVp.dpr})`,
      );
    }
    if (bundle.screenshotDataUrl) {
      lines.push("Reference: Numbered pins (#1, #2, ...) match the markers in the attached annotated screenshot.");
    }
    lines.push("");

    for (const ann of bundle.annotations) {
      const kindLabel = ann.kind === "region" ? "Region" : "Element";
      lines.push(`${ann.number}. [${kindLabel}] ${ann.comment}`);
      if (ann.url && ann.url !== bundle.url) {
        lines.push(`   - Page: ${ann.url}`);
      }
      const el = ann.element;
      if (el) {
        if (el.reactComponent || el.sourceHint) {
          const source = el.sourceHint ? ` (${el.sourceHint})` : "";
          lines.push(`   - Component: ${el.reactComponent || "React"}${source}`);
        }
        if (el.selector) {
          lines.push(`   - Selector: \`${el.selector}\``);
        }
        const meta: string[] = [`<${el.tagName}>`];
        if (el.dataTestId) meta.push(`data-testid="${el.dataTestId}"`);
        if (el.id) meta.push(`id="${el.id}"`);
        if (el.ariaLabel) meta.push(`aria-label="${el.ariaLabel}"`);
        if (el.role) meta.push(`role="${el.role}"`);
        lines.push(`   - Element: ${meta.join(" · ")}`);
        if (el.text) {
          lines.push(`   - Visible text: "${el.text}"`);
        }
        if (el.outerHtmlSnippet) {
          lines.push(`   - HTML: \`${el.outerHtmlSnippet}\``);
        }
        const styleStr = formatStylesLine(el.styles);
        if (styleStr) {
          lines.push(`   - Computed styles: ${styleStr}`);
        }
      }
      if (ann.regionElements && ann.regionElements.length > 0) {
        lines.push("   - Elements inside region:");
        for (const item of ann.regionElements.slice(0, 6)) {
          lines.push(`     - ${summarizeElementLine(item)}`);
        }
      }
      const r = ann.rect;
      const pr = ann.pageRect;
      lines.push(
        `   - Bounds: viewport (${r.x}, ${r.y}, ${r.width}×${r.height}px) · page (${pr.x}, ${pr.y}, ${pr.width}×${pr.height}px)`,
      );
      lines.push("");
    }
    return lines.join("\n").trim();
  });

  const block = sections.join("\n\n---\n\n");
  return body ? `${block}\n\n${body}` : block;
}

/**
 * Draw numbered annotation boxes and badges on top of a fallback browser canvas
 * to produce an annotated PNG data URL when Electron's native `capturePage` is
 * unavailable.
 */
export function burnAnnotationsOntoCanvas(
  sourceCanvas: HTMLCanvasElement | null,
  annotations: readonly BrowserAnnotation[],
  stageWidth: number,
  stageHeight: number,
): string {
  if (!sourceCanvas || sourceCanvas.width === 0 || sourceCanvas.height === 0) return "";
  try {
    const out = document.createElement("canvas");
    out.width = sourceCanvas.width;
    out.height = sourceCanvas.height;
    const ctx = out.getContext("2d");
    if (!ctx) return "";
    ctx.drawImage(sourceCanvas, 0, 0);

    const scaleX = stageWidth > 0 ? out.width / stageWidth : 1;
    const scaleY = stageHeight > 0 ? out.height / stageHeight : 1;

    for (const ann of annotations) {
      const x = ann.rect.x * scaleX;
      const y = ann.rect.y * scaleY;
      const w = Math.max(8, ann.rect.width * scaleX);
      const h = Math.max(8, ann.rect.height * scaleY);

      ctx.save();
      ctx.fillStyle = "rgba(245, 158, 11, 0.14)";
      ctx.strokeStyle = "#f59e0b";
      ctx.lineWidth = Math.max(2, 2 * scaleX);
      ctx.fillRect(x, y, w, h);
      ctx.strokeRect(x, y, w, h);

      const radius = Math.max(12, 12 * scaleX);
      const bx = Math.max(radius + 2, Math.min(out.width - radius - 2, x));
      const by = Math.max(radius + 2, Math.min(out.height - radius - 2, y));
      ctx.beginPath();
      ctx.arc(bx, by, radius, 0, Math.PI * 2);
      ctx.fillStyle = "#f59e0b";
      ctx.fill();
      ctx.lineWidth = Math.max(2, 2 * scaleX);
      ctx.strokeStyle = "#ffffff";
      ctx.stroke();

      ctx.fillStyle = "#0f172a";
      ctx.font = `700 ${Math.round(12 * scaleX)}px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif`;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(String(ann.number), bx, by + 0.5);
      ctx.restore();
    }
    return out.toDataURL("image/png");
  } catch {
    return "";
  }
}

/**
 * Draw numbered annotation boxes and badges onto a PNG data URL (used when
 * annotating over a captured browser snapshot) and return the annotated PNG.
 */
export async function burnAnnotationsOntoImageDataUrl(
  imageDataUrl: string,
  annotations: readonly BrowserAnnotation[],
  stageWidth: number,
  stageHeight: number,
): Promise<string> {
  if (!imageDataUrl || typeof Image === "undefined") return imageDataUrl;
  return new Promise((resolve) => {
    const img = new Image();
    img.onload = () => {
      try {
        const canvas = document.createElement("canvas");
        canvas.width = img.naturalWidth || img.width;
        canvas.height = img.naturalHeight || img.height;
        const ctx = canvas.getContext("2d");
        if (!ctx) {
          resolve(imageDataUrl);
          return;
        }
        ctx.drawImage(img, 0, 0);
        const burned = burnAnnotationsOntoCanvas(canvas, annotations, stageWidth, stageHeight);
        resolve(burned || imageDataUrl);
      } catch {
        resolve(imageDataUrl);
      }
    };
    img.onerror = () => resolve(imageDataUrl);
    img.src = imageDataUrl;
  });
}

interface BrowserAnnotationsState {
  byTarget: Record<string, BrowserAnnotationBundle[]>;
  pendingScreenshots: Record<string, PendingBrowserScreenshot[]>;
  removedScreenshots: Record<string, string[]>;
  focusNonce: Record<string, number>;
  /** Incremented whenever a composer sends & consumes annotations so browser tabs clear their pins. */
  sentNonce: number;
  attachBundle: (
    target: string,
    bundle: Omit<BrowserAnnotationBundle, "id" | "createdAt"> & { id?: string; createdAt?: number },
  ) => string | null;
  /** Create or update a live auto-attached bundle in place; removes it if `annotations` is empty. */
  upsertLiveBundle: (
    target: string,
    bundle: Omit<BrowserAnnotationBundle, "createdAt"> & { createdAt?: number },
  ) => void;
  removeBundle: (target: string, bundleId: string) => void;
  removeAnnotation: (target: string, bundleId: string, annotationId: string) => void;
  takeBundles: (target: string) => BrowserAnnotationBundle[];
  restoreBundles: (target: string, bundles: readonly BrowserAnnotationBundle[]) => void;
  consumePendingScreenshots: (target: string) => PendingBrowserScreenshot[];
  consumeRemovedScreenshots: (target: string) => string[];
  clearTarget: (target: string) => void;
}

export const LIVE_ANNOTATION_SCREENSHOT_NAME = "browser-annotations.png";

/**
 * Attachment filenames owned by staged browser annotation bundles.
 * Those screenshots are surfaced via the compact badge inside
 * `ComposerBrowserAnnotationsStrip` rather than as standalone thumbnails in
 * `ChatAttachmentStrip`, while still travelling with the prompt on send.
 */
export function browserAnnotationScreenshotNames(
  bundles: readonly BrowserAnnotationBundle[],
): ReadonlySet<string> {
  const names = new Set<string>();
  if (bundles.length === 0) return names;
  names.add(LIVE_ANNOTATION_SCREENSHOT_NAME);
  for (const bundle of bundles) {
    if (bundle.screenshotFilename) names.add(bundle.screenshotFilename);
  }
  return names;
}

function collectRemovedScreenshotNames(
  removedBundles: readonly BrowserAnnotationBundle[],
  remainingBundles: readonly BrowserAnnotationBundle[],
): string[] {
  const stillUsed = new Set<string>();
  for (const bundle of remainingBundles) {
    if (bundle.screenshotFilename) stillUsed.add(bundle.screenshotFilename);
  }
  const names = new Set<string>();
  for (const bundle of removedBundles) {
    if (bundle.screenshotFilename && !stillUsed.has(bundle.screenshotFilename)) {
      names.add(bundle.screenshotFilename);
    }
  }
  if (remainingBundles.length === 0) {
    names.add(LIVE_ANNOTATION_SCREENSHOT_NAME);
  }
  return Array.from(names);
}

export const useBrowserAnnotationsStore = create<BrowserAnnotationsState>((set, get) => ({
  byTarget: {},
  pendingScreenshots: {},
  removedScreenshots: {},
  focusNonce: {},
  sentNonce: 0,

  attachBundle: (target, raw) => {
    if (!target || !raw.annotations || raw.annotations.length === 0) return null;
    const id = raw.id || newBundleId();
    const createdAt = raw.createdAt ?? Date.now();
    const stamp = new Date(createdAt).toISOString().replace(/[:.]/g, "-").slice(0, 19);
    const screenshotFilename = raw.screenshotDataUrl
      ? raw.screenshotFilename || `browser-annotations-${stamp}.png`
      : undefined;
    const normalizedAnnotations = raw.annotations.map((ann, idx) => ({
      ...ann,
      number: idx + 1,
    }));
    const bundle: BrowserAnnotationBundle = {
      id,
      url: raw.url,
      pageTitle: raw.pageTitle,
      annotations: normalizedAnnotations,
      screenshotDataUrl: raw.screenshotDataUrl,
      screenshotFilename,
      createdAt,
    };
    set((state) => {
      const existing = state.byTarget[target] ?? [];
      const nextPending = { ...state.pendingScreenshots };
      if (bundle.screenshotDataUrl && screenshotFilename) {
        const shots = nextPending[target] ?? [];
        nextPending[target] = [
          ...shots,
          {
            id,
            dataUrl: bundle.screenshotDataUrl,
            filename: screenshotFilename,
          },
        ];
      }
      return {
        byTarget: { ...state.byTarget, [target]: [...existing, bundle] },
        pendingScreenshots: nextPending,
        focusNonce: { ...state.focusNonce, [target]: (state.focusNonce[target] ?? 0) + 1 },
      };
    });
    return id;
  },

  upsertLiveBundle: (target, raw) => {
    if (!target || !raw.id) return;
    if (!raw.annotations || raw.annotations.length === 0) {
      get().removeBundle(target, raw.id);
      return;
    }
    const normalizedAnnotations = raw.annotations.map((ann, idx) => ({
      ...ann,
      number: idx + 1,
    }));
    const hasShotProp = "screenshotDataUrl" in raw;
    set((state) => {
      const existing = state.byTarget[target] ?? [];
      const idx = existing.findIndex((b) => b.id === raw.id);
      const prev = idx >= 0 ? existing[idx] : undefined;
      const screenshotDataUrl = hasShotProp ? raw.screenshotDataUrl : prev?.screenshotDataUrl;
      const screenshotFilename = screenshotDataUrl
        ? raw.screenshotFilename || prev?.screenshotFilename || LIVE_ANNOTATION_SCREENSHOT_NAME
        : undefined;
      const bundle: BrowserAnnotationBundle = {
        id: raw.id,
        url: raw.url,
        pageTitle: raw.pageTitle,
        annotations: normalizedAnnotations,
        screenshotDataUrl,
        screenshotFilename,
        createdAt: raw.createdAt ?? prev?.createdAt ?? Date.now(),
      };
      const nextList =
        idx >= 0
          ? existing.map((b, i) => (i === idx ? bundle : b))
          : [...existing, bundle];
      const nextPending = { ...state.pendingScreenshots };
      if (hasShotProp && raw.screenshotDataUrl && screenshotFilename) {
        const shots = (nextPending[target] ?? []).filter(
          (s) => s.filename !== screenshotFilename,
        );
        nextPending[target] = [
          ...shots,
          {
            id: raw.id,
            dataUrl: raw.screenshotDataUrl,
            filename: screenshotFilename,
            replace: true,
          },
        ];
      }
      return {
        byTarget: { ...state.byTarget, [target]: nextList },
        pendingScreenshots: nextPending,
      };
    });
  },

  removeBundle: (target, bundleId) => {
    set((state) => {
      const existing = state.byTarget[target];
      if (!existing) return state;
      const removed = existing.filter((b) => b.id === bundleId);
      if (removed.length === 0) return state;
      const filtered = existing.filter((b) => b.id !== bundleId);
      const next = { ...state.byTarget };
      if (filtered.length > 0) next[target] = filtered;
      else delete next[target];
      const removedNames = collectRemovedScreenshotNames(removed, filtered);
      const nextRemoved = { ...state.removedScreenshots };
      if (removedNames.length > 0) {
        nextRemoved[target] = [...(nextRemoved[target] ?? []), ...removedNames];
      }
      const nextPending = { ...state.pendingScreenshots };
      if (nextPending[target]) {
        const dropSet = new Set(removedNames);
        const keptShots = nextPending[target].filter(
          (shot) => shot.id !== bundleId && !dropSet.has(shot.filename),
        );
        if (keptShots.length > 0) nextPending[target] = keptShots;
        else delete nextPending[target];
      }
      return { byTarget: next, pendingScreenshots: nextPending, removedScreenshots: nextRemoved };
    });
  },

  removeAnnotation: (target, bundleId, annotationId) => {
    set((state) => {
      const existing = state.byTarget[target];
      if (!existing) return state;
      const nextBundles: BrowserAnnotationBundle[] = [];
      const removedBundles: BrowserAnnotationBundle[] = [];
      for (const bundle of existing) {
        if (bundle.id !== bundleId) {
          nextBundles.push(bundle);
          continue;
        }
        const kept = bundle.annotations
          .filter((a) => a.id !== annotationId)
          .map((a, idx) => ({ ...a, number: idx + 1 }));
        if (kept.length > 0) {
          nextBundles.push({ ...bundle, annotations: kept });
        } else {
          removedBundles.push(bundle);
        }
      }
      const next = { ...state.byTarget };
      const nextRemoved = { ...state.removedScreenshots };
      const nextPending = { ...state.pendingScreenshots };
      if (nextBundles.length > 0) next[target] = nextBundles;
      else delete next[target];
      if (removedBundles.length > 0) {
        const removedNames = collectRemovedScreenshotNames(removedBundles, nextBundles);
        if (removedNames.length > 0) {
          nextRemoved[target] = [...(nextRemoved[target] ?? []), ...removedNames];
        }
        if (nextPending[target]) {
          const dropIds = new Set(removedBundles.map((b) => b.id));
          const dropNames = new Set(removedNames);
          const keptShots = nextPending[target].filter(
            (shot) => !dropIds.has(shot.id) && !dropNames.has(shot.filename),
          );
          if (keptShots.length > 0) nextPending[target] = keptShots;
          else delete nextPending[target];
        }
      }
      return { byTarget: next, pendingScreenshots: nextPending, removedScreenshots: nextRemoved };
    });
  },

  takeBundles: (target) => {
    const held = get().byTarget[target] ?? [];
    if (held.length === 0) return [];
    set((state) => {
      const next = { ...state.byTarget };
      delete next[target];
      return { byTarget: next, sentNonce: state.sentNonce + 1 };
    });
    return held;
  },

  restoreBundles: (target, bundles) => {
    if (bundles.length === 0) return;
    set((state) => {
      const current = state.byTarget[target] ?? [];
      const seen = new Set(current.map((b) => b.id));
      const merged = [...bundles.filter((b) => !seen.has(b.id)), ...current];
      return { byTarget: { ...state.byTarget, [target]: merged } };
    });
  },

  consumePendingScreenshots: (target) => {
    const list = get().pendingScreenshots[target] ?? [];
    if (list.length === 0) return [];
    set((state) => {
      const next = { ...state.pendingScreenshots };
      delete next[target];
      return { pendingScreenshots: next };
    });
    return list;
  },

  consumeRemovedScreenshots: (target) => {
    const list = get().removedScreenshots[target] ?? [];
    if (list.length === 0) return [];
    set((state) => {
      const next = { ...state.removedScreenshots };
      delete next[target];
      return { removedScreenshots: next };
    });
    return list;
  },

  clearTarget: (target) => {
    set((state) => {
      const next = { ...state.byTarget };
      const nextShots = { ...state.pendingScreenshots };
      const nextRemoved = { ...state.removedScreenshots };
      delete next[target];
      delete nextShots[target];
      delete nextRemoved[target];
      return { byTarget: next, pendingScreenshots: nextShots, removedScreenshots: nextRemoved };
    });
  },
}));
