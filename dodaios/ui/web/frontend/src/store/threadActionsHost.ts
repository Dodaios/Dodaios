import { create } from "zustand";
import type { ThreadSelection } from "./ideThreads";

// The active thread owns its checkout, the window caption owns the insertion point.
export const useThreadActionsHost = create<HTMLDivElement | null>(() => null);
export function setThreadActionsHost(host: HTMLDivElement | null) {
  useThreadActionsHost.setState(host, true);
}

// The IDE renders its chat control here so the caption never imports the editor or chat bundle.
export const useProjectChatHost = create<HTMLDivElement | null>(() => null);
export function setProjectChatHost(host: HTMLDivElement | null) {
  useProjectChatHost.setState(host, true);
}

// While the main chat is covered, the visible panel owns picks in its own project's history.
export const useProjectChatSidebar = create<{
  selection: ThreadSelection;
  pick: (sessionId: string | null) => void;
} | null>(() => null);
