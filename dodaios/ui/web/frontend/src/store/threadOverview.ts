import { create } from "zustand";

/** Where the choice to keep a thread's overview folded away is remembered. */
export const THREAD_OVERVIEW_HIDDEN_KEY = "jarvis.ide.threadOverviewHidden.v1";

function storedHidden(): boolean {
  try {
    return window.localStorage.getItem(THREAD_OVERVIEW_HIDDEN_KEY) === "1";
  } catch {
    return false;
  }
}

interface ThreadOverviewState {
  /** The person folded the overview away; it stays away in every thread until they bring it back. */
  hidden: boolean;
  setHidden: (hidden: boolean) => void;
}

/**
 * The thread layout's overview card: whether the person wants it beside the
 * conversation. The thread's title bar toggles it and the card folds itself,
 * so the answer lives here. A storage write that throws only means the choice
 * does not survive a restart.
 */
export const useThreadOverviewStore = create<ThreadOverviewState>((set) => ({
  hidden: storedHidden(),
  setHidden: (hidden) => {
    try {
      window.localStorage.setItem(THREAD_OVERVIEW_HIDDEN_KEY, hidden ? "1" : "0");
    } catch {
      /* storage unavailable */
    }
    set({ hidden });
  },
}));
