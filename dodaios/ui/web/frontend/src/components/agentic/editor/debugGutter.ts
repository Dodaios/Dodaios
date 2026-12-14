import { useEffect, useMemo, type RefObject } from "react";

import type { EditorTab } from "@/store/codeEditor";
import { isDebuggablePath, isLive, NO_BREAKPOINTS, pausedAt, useDebugStore } from "@/store/debugSessions";
import { modelOf } from "./editorModels";
import { monaco } from "./monacoRuntime";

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
    const last = model.getLineCount();
    const marked = lines.map((line) => Math.min(line, last));
    const collection = editor.createDecorationsCollection([
      ...marked.map((line) => ({
        range: new monaco.Range(line, 1, line, 1),
        options: {
          glyphMarginClassName: unplaced.includes(line) ? "jarvis-debug-breakpoint-unplaced" : "jarvis-debug-breakpoint",
          stickiness: monaco.editor.TrackedRangeStickiness.NeverGrowsWhenTypingAtEdges,
        },
      })),
      ...pausedLines.map((line) => ({
        range: new monaco.Range(Math.min(line, last), 1, Math.min(line, last), 1),
        options: { isWholeLine: true, className: "jarvis-debug-paused-line", glyphMarginClassName: "jarvis-debug-paused-glyph" },
      })),
    ]);
    // After an edit the decorations sit where the code went; the breakpoints follow them.
    const listener = model.onDidChangeContent(() => {
      const moved = collection.getRanges().slice(0, marked.length).map((range) => range.startLineNumber);
      useDebugStore.getState().moveBreakpoints(workspaceId, path, moved);
    });
    return () => {
      listener.dispose();
      collection.clear();
    };
    // The keys stand for the arrays: the same lines must not repaint the margin.
  }, [editorRef, debuggable, fileKey, workspaceId, path, key, lineKey, unplacedKey, pausedKey]);
}
