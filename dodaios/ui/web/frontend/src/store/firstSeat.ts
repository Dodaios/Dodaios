import { create } from "zustand";
import { fetchFirstSeat, seatFirstChat, type FirstSeat } from "@/lib/firstSeat";
import { useAgentChatStore } from "@/store/agentChat";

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

let latest = 0;

export const useFirstSeatStore = create<FirstSeatStore>((set) => ({
  state: null,
  label: "",
  refresh: async () => {
    const request = ++latest;
    try {
      let seat = await fetchFirstSeat();
      if (seat.state === "movable" && (await seatFirstChat(null))) {
        useAgentChatStore.getState().newChat();
        seat = await fetchFirstSeat();
      }
      if (request === latest) set({ state: seat.state, label: seat.label });
    } catch (e) {
      console.warn("first chat: cannot tell whether a provider is connected", e);
      if (request === latest) set({ state: null, label: "" });
    }
  },
}));
