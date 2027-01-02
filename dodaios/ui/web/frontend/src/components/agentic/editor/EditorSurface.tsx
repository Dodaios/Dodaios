import { useEffect, useLayoutEffect, useRef, useState, type MouseEvent } from "react";
import { Loader2 } from "lucide-react";

import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { useCodeEditorStore, type EditorTab } from "@/store/codeEditor";
import { useEditorLanguage } from "./editorLanguage";
import { useDebugGutter } from "./debugGutter";
import { hydrateFileSync, languageFor, loadFile, loadHead, loadHeadText, modelOf, rememberViewState, viewStateOf } from "./editorModels";
import { gutterChanges } from "./lineDiff";
import { EDITOR_OPTIONS, applyTheme, forceTokenizeVisible, monaco } from "./monacoRuntime";
import { renderKindOf } from "./fileKinds";
import { ExtractedPreview, MediaViewer, Notice, RenderedPreview } from "./FileViewers";
import { followColumnCount } from "./followLayout";
import { followColumns, type FollowColumns } from "./followMode";
import { publishSourceLine } from "./markdownScrollSync";

type CodeEditor = monaco.editor.ICodeEditor;

/** Report the cursor, selection and indentation to the status bar. */
function reportCursor(editor: CodeEditor): void {
  const model = editor.getModel();
  const position = editor.getPosition();
  if (!model || !position) {
    useCodeEditorStore.getState().setCursor(null);
    return;
  }
  const selected = (editor.getSelections() ?? []).reduce((sum, range) => sum + model.getValueLengthInRange(range), 0);
  const options = model.getOptions();
  useCodeEditorStore.getState().setCursor({
    line: position.lineNumber,
    column: position.column,
    selected,
    language: model.getLanguageId(),
    insertSpaces: options.insertSpaces,
    tabSize: options.tabSize,
  });
}

function watchCursor(editor: CodeEditor): monaco.IDisposable[] {
  return [
    editor.onDidChangeCursorSelection(() => reportCursor(editor)),
    editor.onDidChangeModel(() => reportCursor(editor)),
    editor.onDidChangeModelOptions(() => reportCursor(editor)),
    // With several editors side by side, the status bar follows the one typed in.
    editor.onDidFocusEditorText(() => reportCursor(editor)),
  ];
}

// Monaco draws its own context menu; the app-wide edit menu must not open on top.
const keepContextMenu = (event: MouseEvent) => event.stopPropagation();

/**
 * The text area of the code editor: one long-lived editor for every edit tab
 * (switching tabs swaps the model and restores that tab's cursor and scroll)
 * and one diff editor, created the first time a Changes entry is opened.
 *
 * In follow mode the edit tab's text continues in further columns beside the
 * long-lived editor, as many as the width fits.
 */
/**
 * A list that opens files on a single click (the Folder and Changes tabs)
 * keeps the keyboard, as in VS Code: Delete, F2 or the arrow keys pressed
 * next must act on the list, not type into the file it just opened.
 */
function keyboardKeptElsewhere(): boolean {
  const held = document.activeElement;
  return held instanceof HTMLElement && held.closest("[data-keeps-keyboard]") !== null;
}

export default function EditorSurface({
  tab,
  rendered,
  follow = false,
  focused = true,
  secondary = false,
  onOpenExternally,
  onJumpToSource,
}: {
  tab: EditorTab;
  /**
   * This editor's group has the keyboard. Only that editor takes the focus
   * when its tab changes and jumps to an "open at line" request.
   */
  focused?: boolean;
  /** Other editors stand beside this one: closing it leaves the status bar to them. */
  secondary?: boolean;
  /** Show a Markdown, HTML or SVG file rendered instead of its source. */
  rendered: boolean;
  /** Lay the file out over several columns that read on from each other. */
  follow?: boolean;
  onOpenExternally: (path: string) => void;
  /** Switch an in-place preview back to source and reveal the 1-based line. */
  onJumpToSource?: (tabKey: string, line: number) => void;
}) {
  const t = useT();
  const codeHost = useRef<HTMLDivElement>(null);
  const columnsHost = useRef<HTMLDivElement>(null);
  const followHosts = useRef<(HTMLDivElement | null)[]>([]);
  const followRef = useRef<FollowColumns | null>(null);
  // The follow-mode columns after the first one; empty while follow mode is off.
  const [followers, setFollowers] = useState<monaco.editor.IStandaloneCodeEditor[]>([]);
  const [columnCount, setColumnCount] = useState(2);
  const diffHost = useRef<HTMLDivElement>(null);
  const editorRef = useRef<monaco.editor.IStandaloneCodeEditor | null>(null);
  const diffRef = useRef<monaco.editor.IStandaloneDiffEditor | null>(null);
  const shown = useRef<string | null>(null);
  const handledReveal = useRef(0);
  const hasKeyboard = useRef(focused);
  hasKeyboard.current = focused;
  const beside = useRef(secondary);
  beside.current = secondary;
  const file = useCodeEditorStore((state) => state.files[tab.fileKey]);
  const reveal = useCodeEditorStore((state) => state.reveal);
  const status = file?.status ?? "loading";
  const [preparing, setPreparing] = useState(false);
  const language = languageFor(tab.path);
  const languageReady = useEditorLanguage(language);
  const ready = status === "ready" && languageReady;
  const renderKind = renderKindOf(tab.path);
  const showRendered = ready && Boolean(renderKind) && (tab.mode === "rendered" || (rendered && tab.mode === "edit"));
  const following = follow && ready && tab.mode === "edit" && !showRendered;

  // Follow the app's light/dark switch synchronously before paint so Monaco never
  // flashes its default light theme in dark mode.
  useLayoutEffect(() => {
    const root = document.documentElement;
    const sync = () => applyTheme(root.classList.contains("dark"));
    sync();
    const observer = new MutationObserver(sync);
    observer.observe(root, { attributes: true, attributeFilter: ["class", "style"] });
    return () => observer.disconnect();
  }, []);

  useLayoutEffect(() => {
    applyTheme(document.documentElement.classList.contains("dark"));
    const editor = monaco.editor.create(codeHost.current!, { ...EDITOR_OPTIONS, model: null, theme: "jarvis" });
    editorRef.current = editor;
    const watchers = watchCursor(editor);
    return () => {
      if (shown.current) rememberViewState(shown.current, editor.saveViewState());
      for (const watcher of watchers) watcher.dispose();
      // The follow columns let go of the lead editor before it goes away.
      followRef.current?.dispose();
      followRef.current = null;
      editor.dispose();
      diffRef.current?.dispose();
      diffRef.current = null;
      editorRef.current = null;
      if (!beside.current) useCodeEditorStore.getState().setCursor(null);
    };
  }, []);

  useLayoutEffect(() => {
    if (languageReady && status === "loading" && !hydrateFileSync(tab.fileKey)) {
      void loadFile(tab.fileKey);
    }
  }, [tab.fileKey, status, languageReady]);

  // Edit tabs: put this tab's model into the shared editor synchronously before paint
  // and force-tokenize the visible viewport so frame 0 is always fully colored.
  useLayoutEffect(() => {
    const editor = editorRef.current;
    const model = modelOf(tab.fileKey);
    if (tab.mode !== "edit" || !ready || !editor || !model) return;
    if (editor.getModel() !== model || shown.current !== tab.key) {
      if (shown.current && editor.getModel()) rememberViewState(shown.current, editor.saveViewState());
      const state = viewStateOf(tab.key);
      const targetLine = reveal?.fileKey === tab.fileKey && reveal.nonce !== handledReveal.current
        ? reveal.line : state?.cursorState?.[0]?.position?.lineNumber ?? 1;
      const cancel = forceTokenizeVisible(model, targetLine, () => setPreparing(false));
      if (cancel) {
        editor.setModel(null);
        shown.current = null;
        setPreparing(true);
        return cancel;
      }
      setPreparing(false);
      editor.setModel(model);
      if (state) editor.restoreViewState(state);
      if (targetLine > 1) editor.render(true);
      shown.current = tab.key;
    }
    if (hasKeyboard.current) {
      reportCursor(editor);
      if (!keyboardKeptElsewhere()) editor.focus();
    }
  }, [tab.key, tab.fileKey, tab.mode, ready, preparing, reveal]);

  // A group that gets the keyboard while nothing holds the focus (the group
  // beside it just closed) puts the cursor back into its text.
  useEffect(() => {
    if (!focused || !ready || tab.mode === "rendered") return;
    const held = document.activeElement;
    if (held && held !== document.body) return;
    (tab.mode === "diff" ? diffRef.current?.getModifiedEditor() : editorRef.current)?.focus();
  }, [focused, ready, tab.mode]);

  // Keep any side-by-side Markdown preview aligned with the source editor's top visible line.
  useEffect(() => {
    const editor = editorRef.current;
    if (tab.mode !== "edit" || renderKind !== "markdown" || !ready || !editor) return;
    const emit = () => {
      const top = editor.getVisibleRanges()[0]?.startLineNumber;
      if (top) publishSourceLine(tab.fileKey, top);
    };
    const listener = editor.onDidScrollChange((event) => {
      if (event.scrollTopChanged) emit();
    });
    return () => listener.dispose();
  }, [tab.fileKey, tab.mode, renderKind, ready]);

  useDebugGutter(editorRef, tab, ready);

  // Follow mode: as many columns as the width fits, re-counted as it changes.
  useEffect(() => {
    const host = columnsHost.current;
    if (!following || !host) return;
    const measure = () => setColumnCount(followColumnCount(host.clientWidth));
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(host);
    return () => observer.disconnect();
  }, [following]);

  useEffect(() => {
    const editor = editorRef.current;
    const hosts = followHosts.current.slice(0, columnCount - 1);
    if (!following || !editor || hosts.length !== columnCount - 1 || hosts.some((host) => !host)) return;
    const columns = followColumns(editor, hosts as HTMLDivElement[]);
    followRef.current = columns;
    const watchers = columns.editors.flatMap(watchCursor);
    setFollowers(columns.editors);
    return () => {
      for (const watcher of watchers) watcher.dispose();
      columns.dispose();
      if (followRef.current === columns) followRef.current = null;
      setFollowers([]);
    };
  }, [following, columnCount]);

  // Gutter markers against the last commit: green added, blue modified, a red
  // notch where lines were deleted. Recomputed shortly after each edit, in
  // every follow-mode column too.
  useEffect(() => {
    const editor = editorRef.current;
    const model = modelOf(tab.fileKey);
    if (tab.mode !== "edit" || !ready || !editor || !model) return;
    let alive = true;
    let base: string | null = null;
    let timer: number | undefined;
    const collections = [editor, ...followers].map((column) => column.createDecorationsCollection());
    const paint = () => {
      if (!alive || base === null || editor.getModel() !== model) {
        for (const collection of collections) collection.clear();
        return;
      }
      const lines = model.getLineCount();
      const changes = gutterChanges(base, model.getValue()) ?? [];
      const decorations = changes.map((change) => {
        const below = change.kind === "deleted" && change.start > lines;
        const start = Math.min(change.start, lines);
        return {
          range: new monaco.Range(start, 1, Math.min(change.end, lines), 1),
          options: {
            isWholeLine: true,
            linesDecorationsClassName: below ? "jarvis-gutter-deleted-below" : `jarvis-gutter-${change.kind}`,
          },
        };
      });
      for (const collection of collections) collection.set(decorations);
    };
    void loadHeadText(tab.fileKey).then((text) => {
      base = text;
      paint();
    });
    const listener = model.onDidChangeContent(() => {
      window.clearTimeout(timer);
      timer = window.setTimeout(paint, 250);
    });
    return () => {
      alive = false;
      window.clearTimeout(timer);
      listener.dispose();
      for (const collection of collections) collection.clear();
    };
  }, [tab.key, tab.fileKey, tab.mode, ready, followers]);

  // Diff tabs: the committed text on the left, the live (editable) buffer on the right.
  const diffBaseRef = useCodeEditorStore((state) => state.diffBases[tab.fileKey]?.ref ?? "");
  useLayoutEffect(() => {
    if (tab.mode !== "diff" || !ready) return;
    let alive = true;
    let watchers: monaco.IDisposable[] = [];
    void loadHead(tab.fileKey).then((original) => {
      const modified = modelOf(tab.fileKey);
      if (!alive || !original || !modified || !diffHost.current) return;
      let diff = diffRef.current;
      if (!diff) {
        diff = monaco.editor.createDiffEditor(diffHost.current, {
          ...EDITOR_OPTIONS,
          minimap: { enabled: false },
          // Each half would pin its own, different scope lines over the top
          // rows, so the two sides stop lining up and a fast scroll leaves a
          // stale header lying on the text.
          stickyScroll: { enabled: false },
          // Both halves scroll together, so the diff overview on the far
          // right is the one scrollbar (drag and wheel go to the modified
          // side). Each half's own bar would draw a second and third copy.
          scrollbar: { ...EDITOR_OPTIONS.scrollbar, vertical: "hidden", verticalScrollbarSize: 0 },
          originalEditable: false,
          renderSideBySide: true,
          useInlineViewWhenSpaceIsLimited: true,
          renderSideBySideInlineBreakpoint: 900,
          theme: "jarvis",
        });
        diffRef.current = diff;
      }
      forceTokenizeVisible(original, 1);
      forceTokenizeVisible(modified, 1);
      diff.setModel({ original, modified });
      const right = diff.getModifiedEditor();
      watchers = watchCursor(right);
      if (hasKeyboard.current) {
        reportCursor(right);
        if (!keyboardKeptElsewhere()) right.focus();
      }
    });
    return () => {
      alive = false;
      diffRef.current?.setModel(null);
      for (const watcher of watchers) watcher.dispose();
    };
  }, [tab.key, tab.fileKey, tab.mode, ready, diffBaseRef]);

  // "Open at line": a Ctrl+click on `file.py:42` in a terminal, or Quick Open's `name:42`.
  useLayoutEffect(() => {
    if (!ready || !reveal || reveal.fileKey !== tab.fileKey || reveal.nonce === handledReveal.current) return;
    // The same file may be open in several groups; only the one the file was
    // opened in jumps to the line.
    if (!hasKeyboard.current) {
      handledReveal.current = reveal.nonce;
      return;
    }
    const editor = tab.mode === "diff" ? diffRef.current?.getModifiedEditor() : editorRef.current;
    if (!editor || editor.getModel() !== modelOf(tab.fileKey)) return;
    handledReveal.current = reveal.nonce;
    const position = { lineNumber: reveal.line, column: reveal.column };
    if (reveal.length > 0) {
      editor.setSelection(new monaco.Selection(reveal.line, reveal.column, reveal.line, reveal.column + reveal.length));
    } else {
      editor.setPosition(position);
    }
    editor.revealPositionInCenter(position, monaco.editor.ScrollType.Immediate);
    editor.render(true);
    editor.focus();
  }, [reveal, ready, preparing, tab.fileKey, tab.mode, tab.key]);

  const external = () => onOpenExternally(tab.path);
  const overlay = (() => {
    if (status === "loading" || (status === "ready" && (!languageReady || (preparing && tab.mode === "edit")))) {
      return (
        <p className="flex h-full items-center justify-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" aria-hidden />
          {t("code_editor.loading")}
        </p>
      );
    }
    if (status === "ready") {
      if (!showRendered || !renderKind) return null;
      const jumpToLine = (line: number) => {
        if (tab.mode === "edit") {
          onJumpToSource?.(tab.key, line);
          return;
        }
        const state = useCodeEditorStore.getState();
        const existingEdit = state.tabs.find((entry) => entry.fileKey === tab.fileKey && entry.mode === "edit");
        state.openFile(tab.workspaceId, tab.path, {
          mode: "edit",
          group: existingEdit?.group,
          preview: false,
          line,
        });
      };
      return (
        <RenderedPreview
          kind={renderKind}
          fileKey={tab.fileKey}
          workspaceId={tab.workspaceId}
          path={tab.path}
          onJumpToLine={jumpToLine}
        />
      );
    }
    if (status === "image" || status === "pdf" || status === "audio" || status === "video") {
      return <MediaViewer kind={status} workspaceId={tab.workspaceId} path={tab.path} onOpenExternally={external} />;
    }
    if (status === "document" || status === "binary" || status === "too_large") {
      const note =
        status === "document" ? t("code_editor.document_note") : status === "binary" ? t("code_editor.binary") : t("code_editor.too_large");
      return <ExtractedPreview workspaceId={tab.workspaceId} path={tab.path} note={note} onOpenExternally={external} />;
    }
    return <Notice message={fill(t("code_editor.load_failed"), { error: file?.error ?? "" })} />;
  })();

  const showCode = ready && tab.mode === "edit" && !showRendered;
  return (
    <div className="relative h-full min-h-0 w-full" data-testid="code-editor-surface" data-language={language}>
      <div
        ref={columnsHost}
        onContextMenu={keepContextMenu}
        data-testid="code-editor-columns"
        data-follow={following ? columnCount : undefined}
        className={cn("absolute inset-0 flex", !showCode && "invisible")}
      >
        <div ref={codeHost} className="relative h-full min-w-0 flex-1" />
        {following &&
          Array.from({ length: columnCount - 1 }, (_, index) => (
            <div
              key={index}
              ref={(host) => {
                followHosts.current[index] = host;
              }}
              data-testid="code-editor-follow-column"
              className="relative h-full min-w-0 flex-1 border-l border-border/70"
            />
          ))}
      </div>
      {/* `hidden`, not `invisible`: Monaco's diff widget writes an inline
          `visibility: visible` on both of its halves, which overrides a hidden
          parent — the last diff then stayed painted over the next edit tab. */}
      <div
        ref={diffHost}
        onContextMenu={keepContextMenu}
        className={cn("absolute inset-0", (tab.mode !== "diff" || !ready) && "hidden")}
      />
      {overlay && <div className="absolute inset-0 bg-background">{overlay}</div>}
    </div>
  );
}
