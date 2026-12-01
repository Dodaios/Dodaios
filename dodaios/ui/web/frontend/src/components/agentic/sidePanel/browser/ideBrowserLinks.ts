import { create } from "zustand";

import { hasEmbeddedDesktopBridge } from "@/lib/embeddedDesktop";
import { openExternalUrl } from "@/lib/openExternal";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";

export interface IdeBrowserLink {
  id: number;
  url: string;
}

interface IdeBrowserLinkState {
  /** The newest link waiting for the Browser tab; a newer click replaces it. */
  pending: IdeBrowserLink | null;
  request: (url: string) => void;
  /** The Browser tab took the link with this id. */
  take: (id: number) => void;
}

let nextId = 1;

export const useIdeBrowserLinkStore = create<IdeBrowserLinkState>((set, get) => ({
  pending: null,
  request: (url) => set({ pending: { id: nextId++, url } }),
  take: (id) => {
    if (get().pending?.id === id) set({ pending: null });
  },
}));

function isWebAddress(url: string): boolean {
  try {
    const parsed = new URL(url);
    return (parsed.protocol === "http:" || parsed.protocol === "https:") && !!parsed.host;
  } catch {
    return false;
  }
}

export async function openLinkInIdeBrowser(url: string): Promise<boolean> {
  if (!url) return false;
  if (!hasEmbeddedDesktopBridge() || !isWebAddress(url)) {
    return openExternalUrl(url);
  }
  useIdeBrowserLinkStore.getState().request(url);
  useIdeSidePanelStore.getState().openTab("browser");
  return true;
}
