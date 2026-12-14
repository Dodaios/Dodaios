import { useEffect, useRef, type RefObject } from "react";

import { SEARCH_FOCUS_EVENT } from "@/components/agentic/sidePanel/search/SearchPanel";
import { tabsOf, useCodeEditorStore, type EditorTab } from "@/store/codeEditor";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { isSectionOnScreen } from "@/store/tiling";
import { saveAll, saveFile } from "./editorModels";
import { renderKindOf } from "./fileKinds";

/** How long after Ctrl+K the second key of the preview shortcut still counts. */
const CHORD_WINDOW_MS = 2000;

interface ShortcutActions {
  requestClose: (keys: string[]) => void;
  toggleRendered: (key: string) => void;
  openPreviewToSide: (tab: EditorTab) => void;
  showSourceFor: (tab: EditorTab) => void;
}

/** Keys for the active editor group, including the two-step side preview shortcut. */
export function useEditorShortcuts(
  workspaceId: string | null,
  stage: RefObject<HTMLDivElement | null>,
  actions: ShortcutActions,
): void {
  const chordAt = useRef(0);
  const latest = useRef(actions);
  latest.current = actions;

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!workspaceId || event.altKey || !isSectionOnScreen("agentic-ide")) return;
      const target = event.target instanceof HTMLElement ? event.target : null;
      // Terminals keep every Ctrl key for their shell.
      if (target?.closest(".xterm")) return;
      const mod = event.ctrlKey || event.metaKey;
      const key = event.key.toLowerCase();
      const state = useCodeEditorStore.getState();
      const host = stage.current;

      if (chordAt.current && Date.now() - chordAt.current < CHORD_WINDOW_MS) {
        if (key === "v" && !event.shiftKey && state.visible && host && (!target || target === document.body || host.contains(target))) {
          const own = tabsOf(state, workspaceId);
          const current = own.find((tab) => tab.key === state.active[workspaceId]) ?? own[own.length - 1];
          if (current && renderKindOf(current.path)) {
            chordAt.current = 0;
            event.preventDefault();
            event.stopPropagation();
            latest.current.openPreviewToSide(current);
            return;
          }
        }
        if (key !== "control" && key !== "meta" && key !== "shift") chordAt.current = 0;
      }

      if (!mod) return;
      if (key === "p" && !event.shiftKey) {
        const field = target?.closest("input, textarea, [contenteditable='true']");
        if (field && !stage.current?.contains(field)) return;
        event.preventDefault();
        event.stopPropagation();
        state.setQuickOpen(true);
        return;
      }
      if (key === "f" && event.shiftKey) {
        event.preventDefault();
        event.stopPropagation();
        useIdeSidePanelStore.getState().openTab("search");
        window.setTimeout(() => window.dispatchEvent(new Event(SEARCH_FOCUS_EVENT)), 0);
        return;
      }
      if (!state.visible || !host) return;
      if (target && target !== document.body && !host.contains(target)) return;
      const own = tabsOf(state, workspaceId);
      const current = own.find((tab) => tab.key === state.active[workspaceId]) ?? own[own.length - 1];
      if (!current) return;
      const handled = () => {
        event.preventDefault();
        event.stopPropagation();
      };
      if (key === "k" && !event.shiftKey && renderKindOf(current.path)) {
        chordAt.current = Date.now();
        return;
      }
      if (key === "s") {
        handled();
        if (event.shiftKey) void saveAll(workspaceId);
        else void saveFile(current.fileKey);
      } else if (key === "w" && !event.shiftKey) {
        handled();
        latest.current.requestClose([current.key]);
      } else if (key === "tab" || key === "pagedown" || key === "pageup") {
        handled();
        state.cycle(workspaceId, event.shiftKey || key === "pageup" ? -1 : 1);
      } else if (key === "t" && event.shiftKey) {
        handled();
        state.reopenClosed(workspaceId);
      } else if (key === "v" && event.shiftKey && renderKindOf(current.path)) {
        if (current.mode === "edit") {
          handled();
          latest.current.toggleRendered(current.key);
        } else if (current.mode === "rendered") {
          handled();
          latest.current.showSourceFor(current);
        }
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [workspaceId, stage]);
}
