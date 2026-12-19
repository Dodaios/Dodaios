/**
 * Area-specific entries for the app-wide right-click menu.
 *
 * The menu in `components/EditContextMenu.tsx` knows only Cut / Copy / Paste /
 * Select all, the same four entries everywhere. A part of the UI that has
 * something of its own to offer (a terminal can be cleared, a link opened)
 * registers a provider on its root element. On a right-click the menu walks up
 * from the clicked element and shows every provider's entries above the edit
 * entries, the innermost area first.
 *
 * Kept free of React, like `editActions.ts`, so a non-React surface (an xterm
 * container) can register entries too.
 */

import type { LucideIcon } from "lucide-react";

export interface ContextAction {
  /** Stable key, unique within one provider. */
  id: string;
  label: string;
  icon?: LucideIcon;
  /** Optional app logo URL (e.g. VS Code, Cursor), used instead of `icon`. */
  image?: string;
  /** True when `image` is a single-colour glyph that should take the text ink. */
  imageMono?: boolean;
  /** Shown right-aligned, e.g. "Ctrl+L". Display only. */
  shortcut?: string;
  /** Muted right-aligned hint, e.g. "Not installed". */
  hint?: string;
  disabled?: boolean;
  run: () => void | Promise<void>;
}

/** Called at right-click time with the element that was clicked. */
export type ContextActionProvider = (target: Element) => ContextAction[];

const PROVIDER_KEY = "__dodaiosContextActions";
const PROVIDER_SELECTOR = "[data-context-actions]";

/** Register entries for `element` and everything inside it. Returns a cleanup. */
export function attachContextActions(
  element: HTMLElement,
  provider: ContextActionProvider,
): () => void {
  element.setAttribute("data-context-actions", "");
  const host = element as unknown as Record<string, unknown>;
  host[PROVIDER_KEY] = provider;
  return () => {
    if (host[PROVIDER_KEY] !== provider) return;
    delete host[PROVIDER_KEY];
    element.removeAttribute("data-context-actions");
  };
}

/**
 * Entries for a right-click on `target`, one group per registered area,
 * innermost first. Groups without entries are left out.
 */
export function collectContextActions(target: Element | null): ContextAction[][] {
  const groups: ContextAction[][] = [];
  let node = target?.closest?.(PROVIDER_SELECTOR) ?? null;
  while (node) {
    const provider = (node as unknown as Record<string, unknown>)[PROVIDER_KEY] as
      | ContextActionProvider
      | undefined;
    if (provider) {
      const actions = provider(target as Element);
      if (actions.length > 0) groups.push(actions);
    }
    node = node.parentElement?.closest(PROVIDER_SELECTOR) ?? null;
  }
  return groups;
}

/** The link under a right-click, if it points somewhere a browser can open. */
export function linkUnder(target: Element | null): string | null {
  const anchor = target?.closest?.<HTMLAnchorElement>("a[href]") ?? null;
  if (!anchor) return null;
  const rawHref = anchor.getAttribute("href") ?? "";
  if (rawHref.startsWith("#")) return null;
  const href = anchor.href;
  return /^(https?:|mailto:)/i.test(href) ? href : null;
}

const LOCAL_HREF_PREFIX = "#jarvis-local=";
const LOCATION_SUFFIX = /(?:#L[1-9]\d*(?:C[1-9]\d*|-L?[1-9]\d*)?|:[1-9]\d*(?::[1-9]\d*|-[1-9]\d*)?|\([1-9]\d*(?:,[1-9]\d*)?\))$/;

export interface FileContextTarget {
  /** The file or folder path as written on the element (without any `:line` suffix). */
  path: string;
  /** Enclosing thread/project directory from `data-file-cwd`, if any. */
  cwd?: string;
  /** Enclosing answer's named folders from `data-file-folders`, if any. */
  folders?: string[];
  /** True when clicking the element opens it in the built-in side editor. */
  canOpenInEditor: boolean;
  /** The clicked file element. */
  element: HTMLElement;
}

function readNamedFolders(el: HTMLElement): string[] | undefined {
  const raw = el.closest<HTMLElement>("[data-file-folders]")?.getAttribute("data-file-folders");
  if (!raw) return undefined;
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return undefined;
    const folders = parsed.filter((item): item is string => typeof item === "string" && item.length > 0);
    return folders.length ? folders : undefined;
  } catch {
    return undefined;
  }
}

/** The local file or folder link under a right-click, if any. */
export function fileUnder(target: Element | null): FileContextTarget | null {
  const el = target?.closest?.<HTMLElement>("[data-file-path], a[href^='#jarvis-local=']") ?? null;
  if (!el) return null;
  let raw = el.getAttribute("data-file-path") ?? "";
  if (!raw) {
    const href = el.getAttribute("href") ?? "";
    if (href.startsWith(LOCAL_HREF_PREFIX)) {
      const encoded = href.slice(LOCAL_HREF_PREFIX.length);
      try {
        raw = decodeURIComponent(encoded);
      } catch {
        raw = encoded;
      }
    }
  }
  const path = raw.trim().replace(LOCATION_SUFFIX, "");
  if (!path) return null;
  const cwd = el.closest<HTMLElement>("[data-file-cwd]")?.getAttribute("data-file-cwd") || undefined;
  const folders = readNamedFolders(el);
  return {
    path,
    cwd,
    folders,
    canOpenInEditor: el.hasAttribute("data-open-in-editor"),
    element: el,
  };
}
