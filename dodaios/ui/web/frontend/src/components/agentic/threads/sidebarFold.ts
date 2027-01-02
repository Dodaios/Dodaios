/**
 * Which project folders and chat groups of the sidebar are open or folded, by
 * id. A row nobody touched is not in here and opens by the list's own rule: a
 * folder as soon as it has threads, a group always. (A "Recent" group beside
 * them was tried for half a day on 2026-12-01 and taken out again: it said
 * everything twice.)
 */
const EXPANSION_KEY = "jarvis.ide.threadExpansion.v2";

/** Raised by `foldInSidebar` for the list on screen. */
export const SIDEBAR_FOLD_EVENT = "jarvis:sidebar-fold";

export function readExpansion(): Record<string, boolean> {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(EXPANSION_KEY) ?? "{}");
    if (!value || typeof value !== "object" || Array.isArray(value)) return {};
    return Object.fromEntries(Object.entries(value).filter(([, open]) => typeof open === "boolean")) as Record<string, boolean>;
  } catch { return {}; /* an optional preference: the defaults stay usable */ }
}

export function saveExpansion(value: Record<string, boolean>): void {
  try { localStorage.setItem(EXPANSION_KEY, JSON.stringify(value)); }
  catch { /* storage blocked — the choice holds for this session only */ }
}

/**
 * Open or fold a project or a chat group from elsewhere in the app. Stored as
 * well as announced: a hidden sidebar has no list to hear it and reads it on
 * its return.
 */
export function foldInSidebar(id: string, open: boolean): void {
  saveExpansion({ ...readExpansion(), [id]: open });
  window.dispatchEvent(new CustomEvent(SIDEBAR_FOLD_EVENT, { detail: { id, open } }));
}
