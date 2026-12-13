import { create } from "zustand";

/** Where the collapsed/expanded choice for the nav sidebar is remembered. */
export const NAV_COLLAPSED_KEY = "jarvis.sidebar.collapsed.v1";

function readCollapsed(): boolean {
  try {
    return window.localStorage.getItem(NAV_COLLAPSED_KEY) === "true";
  } catch {
    return false;
  }
}

interface NavSidebarStore {
  /** The sidebar is deliberately collapsed to its icon rail. */
  collapsed: boolean;
  setCollapsed: (collapsed: boolean) => void;
  /** The list was dragged shut: only the rail stands, whatever `collapsed` says. The shell owns the width and reports it. */
  narrow: boolean;
  /** Bumped to ask the shell for the designed width back. */
  widenNonce: number;
  /** Fold the list away, or bring it back however it was folded. */
  toggle: () => void;
  /** Bring the list back if it is currently collapsed or dragged shut. */
  expand: () => void;
  /** Whether the Extensions navigation column is folded while Plugins/MCPs/Skills is active. */
  extensionsCollapsed: boolean;
  toggleExtensions: () => void;
  setExtensionsCollapsed: (collapsed: boolean) => void;
}

/**
 * The app sidebar's rail state, shared so a view can make room for itself:
 * the thread layout's maximize button folds the sidebar to its rail and back.
 * A storage write that throws only means the choice does not survive a restart.
 */
export const useNavSidebarStore = create<NavSidebarStore>((set, get) => ({
  collapsed: readCollapsed(),
  narrow: false,
  widenNonce: 0,
  extensionsCollapsed: false,
  toggle: () => {
    const { collapsed, narrow, setCollapsed } = get();
    if (!collapsed && !narrow) {
      setCollapsed(true);
      return;
    }
    if (collapsed) setCollapsed(false);
    if (narrow) set((state) => ({ widenNonce: state.widenNonce + 1 }));
  },
  expand: () => {
    const { collapsed, narrow, setCollapsed } = get();
    if (collapsed) setCollapsed(false);
    if (narrow) set((state) => ({ widenNonce: state.widenNonce + 1 }));
  },
  setCollapsed: (collapsed) => {
    try {
      window.localStorage.setItem(NAV_COLLAPSED_KEY, String(collapsed));
    } catch {
      /* storage unavailable */
    }
    set({ collapsed });
  },
  toggleExtensions: () => set((state) => ({ extensionsCollapsed: !state.extensionsCollapsed })),
  setExtensionsCollapsed: (extensionsCollapsed) => set({ extensionsCollapsed }),
}));
