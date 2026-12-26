import { lazy, Suspense, useEffect } from "react";
import { isSectionOnScreen } from "@/store/tiling";
import { useCodeEditorStore } from "@/store/codeEditor";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { SEARCH_FOCUS_EVENT } from "@/components/agentic/sidePanel/search/searchFocusEvent";
import { scheduleIdeEditorWarmup } from "./filePrefetch";

const CodeEditorStage = lazy(() =>
  import("./CodeEditorStage").then((module) => ({ default: module.CodeEditorStage })),
);

/**
 * Lightweight host for `CodeEditorStage`.
 *
 * Keeps the 1,000-line editor chrome, QuickOpen, file-icon sprite, and Monaco
 * model bridge out of the `AgenticIdeView` chunk until a file is actually open
 * or Quick Open (`Ctrl+P`) is triggered, while preserving workspace hot-exit
 * restore and the IDE's `Ctrl+P` / `Ctrl+Shift+F` keyboard shortcuts.
 */
export function CodeEditorHost({
  workspaceId,
  workspacePath,
  stagedPane,
}: {
  workspaceId: string | null;
  workspacePath: string;
  stagedPane: string | null;
}) {
  const shouldMount = useCodeEditorStore(
    (state) =>
      Boolean(workspaceId) &&
      (state.quickOpen ||
        (state.visible && state.tabs.some((tab) => tab.workspaceId === workspaceId))),
  );

  // Restore saved tabs / unsaved backups lazily for this workspace once per window,
  // and warm Monaco chunks during browser idle so the first file click opens instantaneously.
  useEffect(() => {
    if (!workspaceId) return;
    let alive = true;
    const cancelWarmup = scheduleIdeEditorWarmup();
    void import("./editorPersistence")
      .then((module) => {
        if (alive) void module.restoreWorkspace(workspaceId);
      })
      .catch((error: unknown) => {
        if (alive) console.warn("Editor persistence module could not be loaded:", error);
      });
    return () => {
      alive = false;
      cancelWarmup();
    };
  }, [workspaceId]);

  // Handle Ctrl+P (Quick Open) and Ctrl+Shift+F (Search in files) before the
  // full CodeEditorStage chunk has mounted; once mounted, CodeEditorStage owns
  // all editor shortcuts directly.
  useEffect(() => {
    if (!workspaceId || shouldMount) return;
    const onKey = (event: KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey) || event.altKey) return;
      if (!isSectionOnScreen("agentic-ide")) return;
      const target = event.target instanceof HTMLElement ? event.target : null;
      if (target?.closest(".xterm")) return;
      const key = event.key.toLowerCase();
      if (key === "p" && !event.shiftKey) {
        if (target?.closest("input, textarea, [contenteditable='true']")) return;
        event.preventDefault();
        event.stopPropagation();
        useCodeEditorStore.getState().setQuickOpen(true);
        return;
      }
      if (key === "f" && event.shiftKey) {
        event.preventDefault();
        event.stopPropagation();
        useIdeSidePanelStore.getState().openTab("search");
        window.setTimeout(() => window.dispatchEvent(new Event(SEARCH_FOCUS_EVENT)), 0);
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [workspaceId, shouldMount]);

  if (!shouldMount || !workspaceId) return null;

  return (
    <Suspense fallback={null}>
      <CodeEditorStage
        workspaceId={workspaceId}
        workspacePath={workspacePath}
        stagedPane={stagedPane}
      />
    </Suspense>
  );
}
