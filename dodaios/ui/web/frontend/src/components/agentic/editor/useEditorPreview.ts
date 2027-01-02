import { useState } from "react";

import { useCodeEditorStore, type EditorTab } from "@/store/codeEditor";
import { renderKindOf } from "./fileKinds";

/** Preview tab state and actions shared by the editor toolbar, menus and shortcuts. */
export function useEditorPreview(workspaceId: string | null) {
  const [rendered, setRendered] = useState<ReadonlySet<string>>(() => new Set());
  const toggleRendered = (key: string) =>
    setRendered((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  const unrenderTab = (key: string) =>
    setRendered((current) => {
      if (!current.has(key)) return current;
      const next = new Set(current);
      next.delete(key);
      return next;
    });

  const openPreviewToSide = (tab: EditorTab) => {
    if (!workspaceId || !renderKindOf(tab.path)) return;
    // Keep the original pane on source when opening its live preview beside it.
    if (tab.mode === "edit") unrenderTab(tab.key);
    const state = useCodeEditorStore.getState();
    state.focusGroup(workspaceId, tab.group ?? 0);
    state.openToSide(workspaceId, tab.path, { mode: "rendered", preview: false });
  };

  const showSourceFor = (tab: EditorTab) => {
    if (!workspaceId) return;
    if (tab.mode === "edit") {
      unrenderTab(tab.key);
      return;
    }
    const state = useCodeEditorStore.getState();
    const existingEdit = state.tabs.find((entry) => entry.fileKey === tab.fileKey && entry.mode === "edit");
    if (existingEdit) state.activate(existingEdit.key);
    else state.openFile(workspaceId, tab.path, { mode: "edit", group: tab.group, preview: false });
  };

  const jumpToSourceLine = (tabKey: string, line: number) => {
    unrenderTab(tabKey);
    const state = useCodeEditorStore.getState();
    const target = state.tabs.find((entry) => entry.key === tabKey);
    if (target) state.openFile(target.workspaceId, target.path, { mode: "edit", group: target.group, preview: false, line });
  };

  return { rendered, toggleRendered, openPreviewToSide, showSourceFor, jumpToSourceLine };
}
