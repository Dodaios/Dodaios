import { create } from "zustand";
import { fetchFirstSeat, seatFirstChat, type FirstSeat, type FirstSeatPick } from "@/lib/firstSeat";
import { useAgentChatStore } from "@/store/agentChat";
import { rereadCatalogs } from "@/store/agentChatPeers";

interface FirstSeatStore {
  /** null = not asked yet, or the backend could not say. */
  state: FirstSeat["state"] | null;
  label: string;
  /**
   * Ask again. A conversation that never got an answer moves to a provider
   * connected since, so the next message does not fail on the old one.
   */
  refresh: () => Promise<void>;
}

/**
 * Move the front-page chat (`seatFirstChat`) and show it. The coding threads
 * read their catalog again too: it names the local model the chat now runs on,
 * and the Playground opened right after setup starts on it.
 */
export async function moveFirstChat(pick: FirstSeatPick | null): Promise<void> {
  if (!(await seatFirstChat(pick))) return;
  rereadCatalogs();
  useAgentChatStore.getState().newChat();
}

let latest = 0;

export const useFirstSeatStore = create<FirstSeatStore>((set) => ({
  state: null,
  label: "",
  refresh: async () => {
    const request = ++latest;
    try {
      let seat = await fetchFirstSeat();
      if (seat.state === "movable") {
        await moveFirstChat(null);
        seat = await fetchFirstSeat();
      }
      if (request === latest) set({ state: seat.state, label: seat.label });
    } catch (e) {
      console.warn("first chat: cannot tell whether a provider is connected", e);
      if (request === latest) set({ state: null, label: "" });
    }
  },
}));
