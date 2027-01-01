import { create } from "zustand";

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
