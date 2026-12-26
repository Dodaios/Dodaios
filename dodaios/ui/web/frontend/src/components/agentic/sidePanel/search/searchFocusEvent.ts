import { useIdeSidePanelStore } from "@/store/ideSidePanel";

/** Ask the Search tab to take the keyboard (Ctrl+Shift+F). */
export const SEARCH_FOCUS_EVENT = "jarvis:editor-search-focus";

/** The folder a "Find in folder" asked for, until the Search tab picks it up. */
let pendingFolder: string | null = null;

/** Open the Search tab limited to one folder of the workspace ("" = all of it). */
export function searchInFolder(folder: string): void {
  pendingFolder = folder;
  useIdeSidePanelStore.getState().openTab("search");
  window.dispatchEvent(new Event(SEARCH_FOCUS_EVENT));
}

/** Take and clear any pending folder filter once the Search tab mounts or focuses. */
export function takePendingSearchFolder(): string | null {
  const folder = pendingFolder;
  pendingFolder = null;
  return folder;
}
