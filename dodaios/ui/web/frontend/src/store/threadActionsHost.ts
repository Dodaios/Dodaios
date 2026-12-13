import { create } from "zustand";

// The active thread owns its checkout, the window caption owns the insertion point.
export const useThreadActionsHost = create<HTMLDivElement | null>(() => null);
export function setThreadActionsHost(host: HTMLDivElement | null) {
  useThreadActionsHost.setState(host, true);
}
