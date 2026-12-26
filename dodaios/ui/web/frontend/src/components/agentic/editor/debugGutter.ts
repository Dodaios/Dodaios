import { useEffect, useMemo, type RefObject } from "react";

import type { EditorTab } from "@/store/codeEditor";
import { isDebuggablePath, isLive, NO_BREAKPOINTS, pausedAt, useDebugStore } from "@/store/debugSessions";
import { modelOf } from "./editorModels";
import { monaco } from "./monacoRuntime";

/** Did this change put a whole new text into the model (a reload from disk)? */
export function replacesWholeText(
  change: { range: { startLineNumber: number; startColumn: number }; text: string },
  model: { getValueLength: () => number },
): boolean {
  const { startLineNumber, startColumn } = change.range;
  return startLineNumber === 1 && startColumn === 1 && change.text.length > 0 && change.text.length === model.getValueLength();
}

/**
 * The debugger in the editor's margin: a click left of a line number sets or
 * removes a breakpoint, a red dot marks each one, and the line a program is
 * paused on is highlighted. Only in files the debugger can run.
 *
 * Breakpoints follow the text: a line added above one moves it down with its code.
 */
export function useDebugGutter(
  editorRef: RefObject<monaco.editor.IStandaloneCodeEditor | null>,
  tab: EditorTab,
  ready: boolean,
): void {
  const { workspaceId, path, fileKey, key } = tab;
  const debuggable = ready && tab.mode === "edit" && isDebuggablePath(path);
  const breakpoints = useDebugStore((state) => state.breakpoints[workspaceId] ?? NO_BREAKPOINTS);
  const sessions = useDebugStore((state) => state.sessions);

  const lines = useMemo(() => breakpoints.filter((item) => item.path === path).map((item) => item.line), [breakpoints, path]);
  const mine = useMemo(() => sessions.filter((item) => item.workspace_id === workspaceId && isLive(item)), [sessions, workspaceId]);
  // Lines a running program reported it could not stop on.
  const unplaced = useMemo(
    () => mine.flatMap((session) => session.breakpoints.filter((item) => item.path === path && item.verified === false).map((item) => item.line)),
    [mine, path],
  );
  const pausedLines = useMemo(
    () => mine.map(pausedAt).flatMap((at) => (at && at.path === path ? [at.line] : [])),
    [mine, path],
  );
  const lineKey = lines.join(",");
  const unplacedKey = unplaced.join(",");
  const pausedKey = pausedLines.join(",");

  useEffect(() => {
    const editor = editorRef.current;
    if (!editor) return;
    editor.updateOptions({ glyphMargin: debuggable });
    if (!debuggable) return;
    const listener = editor.onMouseDown((event) => {
      if (event.target.type !== monaco.editor.MouseTargetType.GUTTER_GLYPH_MARGIN) return;
      const line = event.target.position?.lineNumber;
      if (line) useDebugStore.getState().toggleBreakpoint(workspaceId, path, line);
    });
    return () => listener.dispose();
  }, [editorRef, debuggable, workspaceId, path, key]);

  useEffect(() => {
    const editor = editorRef.current;
    const model = modelOf(fileKey);
    if (!editor || !debuggable || !model || editor.getModel() !== model) return;
    const marks = () => {
      const last = model.getLineCount();
      return [
        ...lines.map((line) => ({
          range: new monaco.Range(Math.min(line, last), 1, Math.min(line, last), 1),
          options: {
            glyphMarginClassName: unplaced.includes(line) ? "jarvis-debug-breakpoint-unplaced" : "jarvis-debug-breakpoint",
            stickiness: monaco.editor.TrackedRangeStickiness.NeverGrowsWhenTypingAtEdges,
          },
        })),
        ...pausedLines.map((line) => ({
          range: new monaco.Range(Math.min(line, last), 1, Math.min(line, last), 1),
          options: { isWholeLine: true, className: "jarvis-debug-paused-line", glyphMarginClassName: "jarvis-debug-paused-glyph" },
        })),
      ];
    };
    const collection = editor.createDecorationsCollection(marks());
    const listener = model.onDidChangeContent((event) => {
      // The whole text was replaced (the file changed on disk, an agent's edit):
      // the marks cannot tell where their code went, so they stay on their lines.
      if (event.isFlush || event.changes.some((change) => replacesWholeText(change, model))) {
        collection.set(marks());
        return;
      }
      // After an edit the marks sit where the code went; the breakpoints follow them.
      const moved = collection.getRanges().slice(0, lines.length).map((range) => range.startLineNumber);
      useDebugStore.getState().moveBreakpoints(workspaceId, path, moved);
    });
    return () => {
      listener.dispose();
      collection.clear();
    };
    // The keys stand for the arrays: the same lines must not repaint the margin.
  }, [editorRef, debuggable, fileKey, workspaceId, path, key, lineKey, unplacedKey, pausedKey]);
}
