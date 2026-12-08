import { create } from "zustand";

/** Where the open/shut choice for the assistant's panel is remembered. */
export const ASSISTANT_PANEL_KEY = "jarvis.home.assistantPanel.v2";

function readOpen(): boolean {
  try {
    return window.localStorage.getItem(ASSISTANT_PANEL_KEY) === "true";
  } catch {
    // Storage blocked: start closed so the conversation has the stage.
    return false;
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
 * cannot reach each other by props. Closed is the default so the chat starts
 * uncluttered, and a storage write that throws only means the choice does not
 * survive a restart.
 */
export const useAssistantPanelStore = create<AssistantPanelStore>((set, get) => ({
  open: readOpen(),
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
