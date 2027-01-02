import { create } from "zustand";
import { THREAD_FLAG_KINDS, type ThreadFlagKind } from "@/store/threadFlags";

/**
 * Unified sidebar thread filters (BL-007).
 *
 * State filters match with OR within the group; flag filters match with OR
 * within the group ("any" matches every flagged thread); when both groups are
 * active they intersect (AND). Preferences persist per browser profile in
 * localStorage and synchronize across windows via `storage` events.
 */

export type SidebarStateFilter = "in_progress" | "waiting_on_you" | "attention" | "recent";

export const SIDEBAR_STATE_FILTERS: readonly SidebarStateFilter[] = [
  "in_progress",
  "waiting_on_you",
  "attention",
  "recent",
];

/** "none" = no flag filter; "any" = any flagged thread; array = specific flag kinds (OR). */
export type SidebarFlagSelection = "none" | "any" | readonly ThreadFlagKind[];

export interface SidebarFilterSnapshot {
  states: readonly SidebarStateFilter[];
  flags: SidebarFlagSelection;
}

export const SIDEBAR_FILTERS_STORAGE_KEY = "jarvis.sidebar.threadFilters.v1";

const EMPTY_SNAPSHOT: SidebarFilterSnapshot = { states: [], flags: "none" };

const isStateFilter = (value: unknown): value is SidebarStateFilter =>
  typeof value === "string" && (SIDEBAR_STATE_FILTERS as readonly string[]).includes(value);

const isFlagKind = (value: unknown): value is ThreadFlagKind =>
  typeof value === "string" && (THREAD_FLAG_KINDS as readonly string[]).includes(value);

export function parseSidebarFilters(raw: unknown): SidebarFilterSnapshot {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return EMPTY_SNAPSHOT;
  const record = raw as Record<string, unknown>;
  const rawStates = Array.isArray(record.states) ? record.states : [];
  const states: SidebarStateFilter[] = [];
  for (const item of rawStates) {
    if (isStateFilter(item) && !states.includes(item)) states.push(item);
  }
  let flags: SidebarFlagSelection = "none";
  if (record.flags === "any") {
    flags = "any";
  } else if (Array.isArray(record.flags)) {
    const kinds: ThreadFlagKind[] = [];
    for (const item of record.flags) {
      if (isFlagKind(item) && !kinds.includes(item)) kinds.push(item);
    }
    flags = kinds.length > 0 ? kinds : "none";
  }
  return { states, flags };
}

function readStored(): SidebarFilterSnapshot {
  try {
    const raw = localStorage.getItem(SIDEBAR_FILTERS_STORAGE_KEY);
    return raw === null ? EMPTY_SNAPSHOT : parseSidebarFilters(JSON.parse(raw));
  } catch {
    return EMPTY_SNAPSHOT;
  }
}

function writeStored(snapshot: SidebarFilterSnapshot): void {
  try {
    if (snapshot.states.length === 0 && snapshot.flags === "none") {
      localStorage.removeItem(SIDEBAR_FILTERS_STORAGE_KEY);
      return;
    }
    localStorage.setItem(SIDEBAR_FILTERS_STORAGE_KEY, JSON.stringify(snapshot));
  } catch {
    /* optional UI preference: holds for this session when storage is blocked */
  }
}

export function hasActiveSidebarFilters(filter: SidebarFilterSnapshot): boolean {
  if (filter.states.length > 0) return true;
  if (filter.flags === "any") return true;
  return Array.isArray(filter.flags) && filter.flags.length > 0;
}

export function activeSidebarFilterCount(filter: SidebarFilterSnapshot): number {
  const flagCount = filter.flags === "any" ? 1 : Array.isArray(filter.flags) ? filter.flags.length : 0;
  return filter.states.length + flagCount;
}

interface SidebarFiltersStore extends SidebarFilterSnapshot {
  environment: string;
  setEnvironment: (environment: string) => void;
  toggleState: (state: SidebarStateFilter) => void;
  removeState: (state: SidebarStateFilter) => void;
  toggleAnyFlag: () => void;
  toggleFlagKind: (kind: ThreadFlagKind) => void;
  removeFlagKind: (kind: ThreadFlagKind) => void;
  clearFlagFilter: () => void;
  clearAll: () => void;
}

export const useSidebarFiltersStore = create<SidebarFiltersStore>((set, get) => {
  const apply = (next: SidebarFilterSnapshot) => {
    writeStored(next);
    set(next);
  };

  return {
    ...readStored(),
    environment: "all",
    setEnvironment: (environment) => set({ environment }),
    toggleState: (target) => {
      const current = get().states;
      const states = current.includes(target)
        ? current.filter((item) => item !== target)
        : [...current, target];
      apply({ states, flags: get().flags });
    },
    removeState: (target) => {
      const current = get().states;
      if (!current.includes(target)) return;
      apply({ states: current.filter((item) => item !== target), flags: get().flags });
    },
    toggleAnyFlag: () => {
      const nextFlags: SidebarFlagSelection = get().flags === "any" ? "none" : "any";
      apply({ states: get().states, flags: nextFlags });
    },
    toggleFlagKind: (kind) => {
      const current = get().flags;
      let nextFlags: SidebarFlagSelection;
      if (current === "none" || current === "any") {
        nextFlags = [kind];
      } else if (current.includes(kind)) {
        const rest = current.filter((item) => item !== kind);
        nextFlags = rest.length > 0 ? rest : "none";
      } else {
        nextFlags = [...current, kind];
      }
      apply({ states: get().states, flags: nextFlags });
    },
    removeFlagKind: (kind) => {
      const current = get().flags;
      if (!Array.isArray(current) || !current.includes(kind)) return;
      const rest = current.filter((item) => item !== kind);
      apply({ states: get().states, flags: rest.length > 0 ? rest : "none" });
    },
    clearFlagFilter: () => {
      if (get().flags === "none") return;
      apply({ states: get().states, flags: "none" });
    },
    clearAll: () => {
      if (!hasActiveSidebarFilters(get())) return;
      apply(EMPTY_SNAPSHOT);
    },
  };
});

if (typeof window !== "undefined") {
  window.addEventListener("storage", (event) => {
    if (event.key !== SIDEBAR_FILTERS_STORAGE_KEY && event.key !== null) return;
    useSidebarFiltersStore.setState(readStored());
  });
}
