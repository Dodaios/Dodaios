import { create } from "zustand";

/** Where the open/shut choice for the assistant's panel is remembered. */
export const ASSISTANT_PANEL_KEY = "jarvis.home.assistantPanel.v1";

function readOpen(): boolean {
  try {
    return window.localStorage.getItem(ASSISTANT_PANEL_KEY) !== "false";
  } catch {
    // Storage blocked: the panel shows, as it always did.
    return true;
  }
}

interface AssistantPanelStore {
  /** The panel to the right of the assistant's conversation is shown. */
  open: boolean;
  setOpen: (open: boolean) => void;
}

/**
 * The assistant's panel, open or shut. The caption's button sets it and the
 * front page reads it; the two cannot reach each other by props. Open is the
 * default, and a storage write that throws only means the choice does not
 * survive a restart.
 */
export const useAssistantPanelStore = create<AssistantPanelStore>((set) => ({
  open: readOpen(),
  setOpen: (open) => {
    try {
      window.localStorage.setItem(ASSISTANT_PANEL_KEY, String(open));
    } catch {
      /* storage unavailable */
    }
    set({ open });
  },
}));
