/**
 * How a running call looks in this window: the docked call window with its
 * transcript (default), or the assistant's look alone (orb-only, opt-in).
 *
 * A per-window preference stored in localStorage; unreadable or blocked
 * storage keeps the default view.
 */
import { create } from "zustand";

export const CALL_VIEW_STORAGE_KEY = "dodaios.callView.v1";

function readOrbOnly(): boolean {
  try {
    const raw = window.localStorage.getItem(CALL_VIEW_STORAGE_KEY);
    if (!raw) return false;
    const parsed = JSON.parse(raw) as { orbOnly?: unknown };
    return typeof parsed.orbOnly === "boolean" ? parsed.orbOnly : false;
  } catch {
    return false; // unreadable storage keeps the default docked call window
  }
}

interface CallViewState {
  orbOnly: boolean;
  setOrbOnly: (orbOnly: boolean) => void;
}

export const useCallView = create<CallViewState>((set) => ({
  orbOnly: readOrbOnly(),
  setOrbOnly: (orbOnly) => {
    set({ orbOnly });
    try {
      window.localStorage.setItem(CALL_VIEW_STORAGE_KEY, JSON.stringify({ orbOnly }));
    } catch {
      // storage refused: the choice holds for this window until reload
    }
  },
}));
