import { create } from "zustand";

/** Where the open/shut choice for the assistant's panel is remembered. */
export const ASSISTANT_PANEL_KEY = "jarvis.home.assistantPanel.v3";

export function readAssistantPanelOpen(): boolean {
  try {
    return window.localStorage.getItem(ASSISTANT_PANEL_KEY) !== "false";
  } catch {
    // Storage blocked: start open so the assistant panel is visible by default.
    return true;
  }
}

interface AssistantPanelStore {
  /** The panel to the right of the assistant's conversation is shown. */
  open: boolean;
  setOpen: (open: boolean) => void;
  toggle: () => void;
}

/**
 * The assistant's panel, open or shut. Both the top-center pet badge in the
 * Dodaios chat and the window caption button read and update it; the two
 * cannot reach each other by props. Open is the default so the assistant's
 * routines, computers, recent activity and outputs are visible right away,
 * while toggling persists the user's choice across restarts.
 */
export const useAssistantPanelStore = create<AssistantPanelStore>((set, get) => ({
  open: readAssistantPanelOpen(),
  setOpen: (open) => {
    try {
      window.localStorage.setItem(ASSISTANT_PANEL_KEY, String(open));
    } catch {
      /* storage unavailable */
    }
    set({ open });
  },
  toggle: () => get().setOpen(!get().open),
}));
