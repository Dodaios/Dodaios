import { create } from "zustand";
import { persist } from "zustand/middleware";
import { toggled } from "@/lib/agentProviderPrefs";

interface AgentRailPreferences {
  favoritesOnly: boolean;
  favorites: string[];
  hidden: string[];
  toggleFilter: () => void;
  toggleFavorite: (id: string) => void;
  toggleHidden: (id: string) => void;
}

export const useAgentRailPreferences = create<AgentRailPreferences>()(persist((set) => ({
  favoritesOnly: false,
  favorites: [],
  hidden: [],
  toggleFilter: () => set((state) => ({ favoritesOnly: !state.favoritesOnly })),
  toggleFavorite: (id) => set((state) => ({ favorites: toggled(state.favorites, [id], state.favorites.includes(id)) })),
  toggleHidden: (id) => set((state) => ({ hidden: toggled(state.hidden, [id], state.hidden.includes(id)) })),
}), { name: "jarvis.ide.agentRail" }));
