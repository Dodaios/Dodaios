import { create } from "zustand";

export interface CommandPaletteStore {
  open: boolean;
  initialQuery: string;
  show: (initialQuery?: string) => void;
  hide: () => void;
  toggle: () => void;
}

export const useCommandPaletteStore = create<CommandPaletteStore>((set) => ({
  open: false,
  initialQuery: "",
  show: (initialQuery = "") => set({ open: true, initialQuery }),
  hide: () => set({ open: false, initialQuery: "" }),
  toggle: () => set((s) => (s.open ? { open: false, initialQuery: "" } : { open: true, initialQuery: "" })),
}));
