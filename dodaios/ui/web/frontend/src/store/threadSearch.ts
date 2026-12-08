import { create } from "zustand";

/**
 * Whether the search over the coding chats is open. Its button stands in the
 * sidebar's head and its window belongs to the list below (`ThreadTree`);
 * the two cannot reach each other by props.
 */
export const useThreadSearchStore = create<{ open: boolean; setOpen: (open: boolean) => void }>((set) => ({
  open: false,
  setOpen: (open) => set({ open }),
}));
