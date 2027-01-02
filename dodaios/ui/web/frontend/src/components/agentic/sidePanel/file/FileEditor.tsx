import { useEffect, useLayoutEffect, useMemo, useRef, useState, type MouseEvent } from "react";
import { Plus } from "lucide-react";

import { SaveConflictError, saveTextFile, type LineEnding } from "@/components/agentic/editor/editorApi";
import { useEditorLanguage } from "@/components/agentic/editor/editorLanguage";
import { languageFor } from "@/components/agentic/editor/editorModels";
import { publishSourceLine } from "@/components/agentic/editor/markdownScrollSync";
import { seedCachedTextFile } from "@/components/agentic/editor/filePrefetch";
import { EDITOR_OPTIONS, applyTheme, forceTokenizeVisible, monaco } from "@/components/agentic/editor/monacoRuntime";
import type { DiffHunk } from "@/components/agentic/sidePanel/explorer/explorerApi";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { extractEditorDiff } from "./editHunks";
import { EditorCommentZone } from "./EditorCommentZone";
import { discardDraft, getDraft, setDraft } from "./fileDrafts";
import { InlineCommentComposer } from "./InlineCommentBox";

/** What the editor hands back once a save reached the disk, so the tab's own copy stays current. */
export interface SavedFile {
  text: string;
  version: string;
  encoding: string;
  eol: LineEnding;
}

// Monaco draws its own context menu; the app-wide edit menu must not open on top.
const keepContextMenu = (event: MouseEvent) => event.stopPropagation();

type Status = "idle" | "saving" | "conflict" | "error";

interface SideModelEntry {
  model: monaco.editor.ITextModel;
  baseText: string;
  baseVersion: string;
  baseEncoding: string;
  savedId: number;
  diskVersion: string | null;
  status: Status;
}

/**
 * LRU pool of Monaco models for the side File tab so switching between files
 * swaps models in ~0.2 ms (just like VS Code) instead of disposing and
 * recreating Monaco on every click.
 */
const MAX_SIDE_MODELS = 32;
const sideModels = new Map<string, SideModelEntry>();

function sideModelKey(workspaceId: string, path: string): string {
  return `${workspaceId}\0${path}`;
}

function evictOverflowModels(keepKey: string): void {
  if (sideModels.size <= MAX_SIDE_MODELS) return;
  for (const [key, entry] of sideModels) {
    if (sideModels.size <= MAX_SIDE_MODELS) break;
    if (key === keepKey) continue;
    // Never evict a model that still has unsaved edits.
    if (!entry.model.isDisposed() && entry.model.getAlternativeVersionId() !== entry.savedId) continue;
    sideModels.delete(key);
    if (!entry.model.isDisposed()) entry.model.dispose();
  }
}

function getOrSyncSideModel(
  workspaceId: string,
  path: string,
  text: string,
  version: string,
  encoding: string,
  eol: LineEnding,
): SideModelEntry {
  const key = sideModelKey(workspaceId, path);
  const targetEol = eol === "\r\n" ? monaco.editor.EndOfLineSequence.CRLF : monaco.editor.EndOfLineSequence.LF;
  const existing = sideModels.get(key);
  if (existing && !existing.model.isDisposed()) {
    // Refresh LRU order.
    sideModels.delete(key);
    sideModels.set(key, existing);
    const { model } = existing;
    const expectedLang = languageFor(path);
    if (model.getLanguageId() !== expectedLang) {
      monaco.editor.setModelLanguage(model, expectedLang);
    }
    const isDirty = model.getAlternativeVersionId() !== existing.savedId;
    if (existing.baseVersion !== version || existing.baseText !== text) {
      if (!isDirty) {
        if (model.getValue() !== text) model.setValue(text);
        model.setEOL(targetEol);
        existing.savedId = model.getAlternativeVersionId();
        existing.baseText = text;
        existing.baseVersion = version;
        existing.baseEncoding = encoding;
        existing.diskVersion = null;
        existing.status = "idle";
      } else {
        existing.diskVersion = version;
        existing.status = "conflict";
      }
    } else if (!isDirty) {
      // Reload after discarding draft: sync back to disk if draft was dropped externally.
      const draft = getDraft(workspaceId, path);
      if (!draft && model.getValue() !== text) {
        model.setValue(text);
        model.setEOL(targetEol);
        existing.savedId = model.getAlternativeVersionId();
      }
    }
    return existing;
  }

  const uri = monaco.Uri.from({ scheme: "jarvis-side-file", path: `/${encodeURIComponent(workspaceId)}/${path}` });
  const stale = monaco.editor.getModel(uri);
  if (stale && !stale.isDisposed()) stale.dispose();

  const model = monaco.editor.createModel(text, languageFor(path), uri);
  // Text without a line break says nothing about its line ending; set it
  // before the saved marker is taken so a fresh load is never dirty.
  model.setEOL(targetEol);
  const savedId = model.getAlternativeVersionId();

  let status: Status = "idle";
  let diskVersion: string | null = null;
  const draft = getDraft(workspaceId, path);
  if (draft && draft.text !== text) {
    model.pushEditOperations([], [{ range: model.getFullModelRange(), text: draft.text }], () => null);
    model.pushStackElement();
    // The disk moved on while the edits waited: they are not based on what is there now.
    if (draft.version !== version) {
      diskVersion = version;
      status = "conflict";
    }
  }

  const entry: SideModelEntry = {
    model,
    baseText: text,
    baseVersion: version,
    baseEncoding: encoding,
    savedId,
    diskVersion,
    status,
  };
  sideModels.set(key, entry);
  evictOverflowModels(key);
  return entry;
}

/** Drop a cached Monaco model on explicit reload so fresh disk text starts with a clean undo stack. */
export function resetSideEditorModel(workspaceId: string, path: string): void {
  const key = sideModelKey(workspaceId, path);
  const entry = sideModels.get(key);
  if (!entry) return;
  sideModels.delete(key);
  if (!entry.model.isDisposed()) entry.model.dispose();
}

/**
 * The File tab's editor: one long-lived Monaco editor with a model LRU cache
 * (just like VS Code), inline red/green diff overlays, Ctrl/Cmd+S saving, and
 * synchronous tokenization before the very first frame paints.
 */
export default function FileEditor({
  workspaceId,
  path,
  text,
  version,
  encoding,
  eol,
  line,
  syncFileKey,
  onChange,
  focusSeq,
  diffHunks,
  onSaved,
  onReload,
  review,
}: {
  workspaceId: string;
  /** The path the server reads and writes the file by. */
  path: string;
  text: string;
  version: string;
  encoding: string;
  eol: LineEnding;
  /** The line the click pointed at; the editor opens there. */
  line?: number;
  /** Optional scroll-sync key shared with a live Markdown preview beside this editor. */
  syncFileKey?: string;
  /** Live buffer updates so a side-by-side or toggled preview stays current before save. */
  onChange?: (text: string) => void;
  /** Incremented when an action (like double-clicking a diff line) wants immediate editor focus. */
  focusSeq?: number;
  /** Diff hunks rendered inline as green added lines and red deleted-line zones inside the editor. */
  diffHunks?: DiffHunk[] | null;
  onSaved: (saved: SavedFile) => void;
  /** Read the file from disk again, dropping the unsaved text. */
  onReload: () => void;
  review?: {
    displayPath: string;
    onAddComment: (input: {
      startLine: number;
      endLine: number;
      side: "new";
      codeSnippet: string;
      comment: string;
    }) => void;
  };
}) {
  const t = useT();
  const languageReady = useEditorLanguage(languageFor(path));
  const [preparing, setPreparing] = useState(false);
  const host = useRef<HTMLDivElement>(null);
  const editorRef = useRef<monaco.editor.IStandaloneCodeEditor | null>(null);
  const diffDecorationsRef = useRef<monaco.editor.IEditorDecorationsCollection | null>(null);
  const diffZoneIdsRef = useRef<string[]>([]);
  const diffZoneNodesRef = useRef<HTMLDivElement[]>([]);
  const contentListenerRef = useRef<monaco.IDisposable | null>(null);
  const activeEntryRef = useRef<SideModelEntry | null>(null);
  const activeFileRef = useRef({ workspaceId, path });
  activeFileRef.current = { workspaceId, path };
  const scrolledFileKeyRef = useRef<string | null>(null);
  const diffOverlay = useMemo(
    () => (diffHunks && diffHunks.length > 0 ? extractEditorDiff(diffHunks) : null),
    [diffHunks],
  );
  const callbacks = useRef({ onSaved, onChange });
  callbacks.current = { onSaved, onChange };
  const syncKeyRef = useRef(syncFileKey);
  syncKeyRef.current = syncFileKey;
  const [dirty, setDirty] = useState(false);
  const [status, setStatus] = useState<Status>("idle");
  const [error, setError] = useState("");
  const [hoverGutter, setHoverGutter] = useState<{ line: number; top: number; left: number } | null>(null);
  const [commentRange, setCommentRange] = useState<{ startLine: number; endLine: number; snippet: string; rawCode: string } | null>(null);
  const save = useRef<(overwrite?: boolean) => Promise<void>>(async () => {});

  save.current = async (overwrite = false) => {
    const entry = activeEntryRef.current;
    const model = editorRef.current?.getModel();
    const { workspaceId: currentWs, path: currentPath } = activeFileRef.current;
    if (!entry || !model || model !== entry.model || entry.status === "saving") return;
    entry.status = "saving";
    setStatus("saving");
    const sent = model.getAlternativeVersionId();
    const value = model.getValue();
    try {
      const saved = await saveTextFile(currentWs, {
        path: currentPath,
        text: value,
        expectedVersion: overwrite ? entry.diskVersion : entry.baseVersion,
        encoding: entry.baseEncoding,
        // Overwriting a file that was deleted meanwhile writes it again.
        create: overwrite && entry.diskVersion === null,
      });
      entry.baseText = value;
      entry.baseVersion = saved.version;
      entry.baseEncoding = saved.encoding;
      entry.savedId = sent;
      entry.diskVersion = null;
      entry.status = "idle";
      seedCachedTextFile(currentWs, currentPath, { ...saved, text: value });
      const stillDirty = model.getAlternativeVersionId() !== sent;
      if (stillDirty) setDraft(currentWs, currentPath, { text: model.getValue(), version: saved.version });
      else discardDraft(currentWs, currentPath);
      // A late save belongs to the original file, even if another editor is now active.
      if (activeEntryRef.current !== entry) return;
      setDirty(stillDirty);
      setStatus("idle");
      callbacks.current.onSaved({ text: value, version: saved.version, encoding: saved.encoding, eol: saved.eol });
    } catch (failure) {
      if (failure instanceof SaveConflictError) {
        entry.diskVersion = failure.currentVersion;
        entry.status = "conflict";
        if (activeEntryRef.current === entry) setStatus("conflict");
      } else {
        entry.status = "error";
        if (activeEntryRef.current === entry) {
          setError((failure as Error).message);
          setStatus("error");
        }
      }
    }
  };

  // Follow the app's light/dark switch synchronously before paint.
  useLayoutEffect(() => {
    const root = document.documentElement;
    const sync = () => applyTheme(root.classList.contains("dark"));
    sync();
    const observer = new MutationObserver(sync);
    observer.observe(root, { attributes: true, attributeFilter: ["class", "style"] });
    return () => observer.disconnect();
  }, []);

  // Create one long-lived Monaco editor instance once on mount and reuse it across all file switches.
  useLayoutEffect(() => {
    if (!host.current) return;
    applyTheme(document.documentElement.classList.contains("dark"));
    const editor = monaco.editor.create(host.current, {
      ...EDITOR_OPTIONS,
      model: null,
      theme: "jarvis",
      readOnly: false,
      // A narrow side panel has no room for either.
      minimap: { enabled: false },
      stickyScroll: { enabled: false },
    });
    editorRef.current = editor;
    editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS, () => void save.current());
    const moveListener = editor.onMouseMove((event) => {
      const lineNumber = event.target.position?.lineNumber ?? event.target.range?.startLineNumber;
      if (!lineNumber) return;
      const top = editor.getTopForLineNumber(lineNumber) - editor.getScrollTop();
      const layout = editor.getLayoutInfo();
      if (top < -16 || top >= layout.height) { setHoverGutter(null); return; }
      const clampedTop = Math.max(2, top);
      const left = Math.max(4, layout.contentLeft - 22);
      setHoverGutter((prev) => (prev && prev.line === lineNumber && prev.top === clampedTop && prev.left === left ? prev : { line: lineNumber, top: clampedTop, left }));
    });
    const scrollListener = editor.onDidScrollChange((event) => {
      setHoverGutter(null);
      if (!event.scrollTopChanged || !syncKeyRef.current) return;
      const top = editor.getVisibleRanges()[0]?.startLineNumber;
      if (top) publishSourceLine(syncKeyRef.current, top);
    });
    const layoutListener = editor.onDidLayoutChange((info) => {
      const padLeft = `${Math.max(16, info.contentLeft)}px`;
      for (const node of diffZoneNodesRef.current) {
        node.style.paddingLeft = padLeft;
      }
    });
    return () => {
      layoutListener.dispose();
      contentListenerRef.current?.dispose();
      contentListenerRef.current = null;
      diffDecorationsRef.current?.clear();
      diffDecorationsRef.current = null;
      if (diffZoneIdsRef.current.length > 0) {
        editor.changeViewZones((accessor) => {
          for (const id of diffZoneIdsRef.current) accessor.removeZone(id);
        });
        diffZoneIdsRef.current = [];
        diffZoneNodesRef.current = [];
      }
      moveListener.dispose();
      scrollListener.dispose();
      editor.setModel(null);
      editor.dispose();
      activeEntryRef.current = null;
      editorRef.current = null;
    };
  }, []);

  // Never attach a model until its tokenizer can run synchronously.
  useLayoutEffect(() => {
    const editor = editorRef.current;
    if (!editor) return;
    const detach = () => {
      contentListenerRef.current?.dispose();
      activeEntryRef.current = null;
      editor.setModel(null);
    };
    if (!languageReady) return detach();
    const entry = getOrSyncSideModel(workspaceId, path, text, version, encoding, eol);
    const { model } = entry;
    const targetLine = line && line > 0 ? line : (diffOverlay?.firstChangedLine ?? 1);
    const cancel = forceTokenizeVisible(model, targetLine, () => setPreparing(false));
    if (cancel) {
      detach();
      setPreparing(true);
      return cancel;
    }
    activeEntryRef.current = entry;
    setPreparing(false);

    const switchedModel = editor.getModel() !== model;
    if (switchedModel) {
      // A hidden tab reports zero width until the next ResizeObserver callback.
      if (editor.getLayoutInfo().width !== host.current?.clientWidth) editor.layout();
      editor.setModel(model);
      setHoverGutter(null);
      setCommentRange(null);
      setError("");
      scrolledFileKeyRef.current = null;
    }

    contentListenerRef.current?.dispose();
    const track = () => {
      const value = model.getValue();
      const changed = model.getAlternativeVersionId() !== entry.savedId;
      setDirty(changed);
      callbacks.current.onChange?.(value);
      if (changed) setDraft(workspaceId, path, { text: value, version: entry.baseVersion });
      else discardDraft(workspaceId, path);
    };
    track();
    setStatus(entry.status);
    contentListenerRef.current = model.onDidChangeContent(track);

    const fileScrollKey = `${workspaceId}\0${path}\0${line ?? ""}`;
    const resetTarget = !line && scrolledFileKeyRef.current !== null && !scrolledFileKeyRef.current.endsWith("\0diff");
    if (line && line > 0 && (switchedModel || scrolledFileKeyRef.current !== fileScrollKey)) {
      const target = Math.min(line, model.getLineCount());
      editor.setPosition({ lineNumber: target, column: 1 });
      editor.revealLineInCenter(target, monaco.editor.ScrollType.Immediate);
      scrolledFileKeyRef.current = fileScrollKey;
    } else if ((switchedModel || resetTarget) && diffOverlay?.firstChangedLine) {
      const target = Math.min(model.getLineCount(), Math.max(1, diffOverlay.firstChangedLine));
      editor.setPosition({ lineNumber: target, column: 1 });
      editor.revealLineInCenter(target, monaco.editor.ScrollType.Immediate);
      scrolledFileKeyRef.current = `${workspaceId}\0${path}\0diff`;
    } else if (switchedModel || resetTarget) {
      scrolledFileKeyRef.current = null;
      editor.setScrollTop(0, monaco.editor.ScrollType.Immediate);
      editor.setPosition({ lineNumber: 1, column: 1 });
    }
    if (resetTarget || (line && line > 0) || (switchedModel && targetLine > 1)) editor.render(true);
    if (focusSeq) {
      editor.focus();
      requestAnimationFrame(() => editorRef.current?.focus());
    }
  }, [workspaceId, path, text, version, encoding, eol, line, languageReady, preparing]);

  // Paint inline green added lines and red deleted-line zones before the first frame paints.
  useLayoutEffect(() => {
    const editor = editorRef.current;
    const model = editor?.getModel();
    if (!editor || !model) return;

    const maxLine = model.getLineCount();
    const decorations: monaco.editor.IModelDeltaDecoration[] = [];
    if (diffOverlay) {
      for (const lineNo of diffOverlay.addedLines) {
        if (lineNo < 1 || lineNo > maxLine) continue;
        decorations.push({
          range: new monaco.Range(lineNo, 1, lineNo, 1),
          options: {
            isWholeLine: true,
            className: "jarvis-diff-added-line",
            linesDecorationsClassName: "jarvis-gutter-added",
            overviewRuler: {
              color: "#2ea043",
              position: monaco.editor.OverviewRulerLane.Left,
            },
          },
        });
      }
      for (const block of diffOverlay.deletedBlocks) {
        const anchorLine = Math.min(maxLine, Math.max(1, block.afterLineNumber));
        decorations.push({
          range: new monaco.Range(anchorLine, 1, anchorLine, 1),
          options: {
            linesDecorationsClassName: block.afterLineNumber === 0 ? "jarvis-gutter-deleted" : "jarvis-gutter-deleted-below",
            overviewRuler: {
              color: "#f85149",
              position: monaco.editor.OverviewRulerLane.Left,
            },
          },
        });
      }
    }

    if (!diffDecorationsRef.current) {
      diffDecorationsRef.current = editor.createDecorationsCollection(decorations);
    } else {
      diffDecorationsRef.current.set(decorations);
    }

    const contentLeft = Math.max(16, editor.getLayoutInfo().contentLeft);
    const nextNodes: HTMLDivElement[] = [];
    editor.changeViewZones((accessor) => {
      for (const id of diffZoneIdsRef.current) accessor.removeZone(id);
      diffZoneIdsRef.current = [];
      if (!diffOverlay) return;
      for (const block of diffOverlay.deletedBlocks) {
        const domNode = document.createElement("div");
        domNode.className = "jarvis-diff-deleted-zone";
        domNode.style.paddingLeft = `${contentLeft}px`;
        for (const removedLine of block.lines) {
          const row = document.createElement("div");
          row.className = "jarvis-diff-deleted-row";
          const sign = document.createElement("span");
          sign.className = "jarvis-diff-deleted-sign";
          sign.textContent = "−";
          row.appendChild(sign);
          row.appendChild(document.createTextNode(removedLine || " "));
          domNode.appendChild(row);
        }
        nextNodes.push(domNode);
        const zoneId = accessor.addZone({
          afterLineNumber: Math.min(maxLine, Math.max(0, block.afterLineNumber)),
          heightInLines: block.lines.length,
          domNode,
        });
        diffZoneIdsRef.current.push(zoneId);
      }
    });
    diffZoneNodesRef.current = nextNodes;

    // When a streamed git diff arrives right after opening (with no explicit :line target),
    // reveal the first changed line cleanly and ensure it is already tokenized.
    const diffScrollKey = `${workspaceId}\0${path}\0diff`;
    if (!line && scrolledFileKeyRef.current === null && diffOverlay?.firstChangedLine) {
      const target = Math.min(maxLine, Math.max(1, diffOverlay.firstChangedLine));
      forceTokenizeVisible(model, target);
      editor.setPosition({ lineNumber: target, column: 1 });
      editor.revealLineInCenter(target, monaco.editor.ScrollType.Immediate);
      scrolledFileKeyRef.current = diffScrollKey;
    }
  }, [workspaceId, path, diffOverlay, line, languageReady, preparing]);

  useEffect(() => {
    const editor = editorRef.current;
    const model = editor?.getModel();
    if (!editor || !model || !focusSeq) return;
    if (line && line > 0) {
      const target = Math.min(line, model.getLineCount());
      forceTokenizeVisible(model, target);
      editor.setPosition({ lineNumber: target, column: 1 });
      editor.revealLineInCenter(target, monaco.editor.ScrollType.Immediate);
    }
    editor.focus();
    requestAnimationFrame(() => editorRef.current?.focus());
  }, [focusSeq, line, languageReady, preparing]);

  const showBar = dirty || status !== "idle";
  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="side-file-editor" aria-busy={!languageReady || preparing}>
      {(!languageReady || preparing) && (
        <span role="status" className="p-3 text-sm text-muted-foreground">{t("ide_side_panel.file.loading")}</span>
      )}
      {languageReady && !preparing && showBar && (
        <div
          role="status"
          data-testid="side-file-editor-bar"
          className="flex shrink-0 flex-wrap items-center gap-2 border-b border-border px-3 py-1.5 text-xs text-muted-foreground"
        >
          <span className="min-w-0 flex-1">
            {status === "conflict"
              ? t("ide_side_panel.file.conflict")
              : status === "error"
                ? fill(t("ide_side_panel.file.save_failed"), { error })
                : status === "saving"
                  ? t("ide_side_panel.file.saving")
                  : t("ide_side_panel.file.unsaved")}
          </span>
          {status === "conflict" ? (
            <>
              <BarButton onClick={() => void save.current(true)}>{t("ide_side_panel.file.overwrite")}</BarButton>
              <BarButton onClick={onReload}>{t("ide_side_panel.file.discard")}</BarButton>
            </>
          ) : (
            <BarButton disabled={status === "saving"} primary onClick={() => void save.current()}>
              {t("ide_side_panel.file.save")}
            </BarButton>
          )}
        </div>
      )}
      {commentRange && review && editorRef.current && (
        <EditorCommentZone editor={editorRef.current} afterLineNumber={commentRange.endLine}>
          <InlineCommentComposer
            displayPath={review.displayPath}
            startLine={commentRange.startLine}
            endLine={commentRange.endLine}
            codeForSuggestion={commentRange.rawCode}
            onCancel={() => setCommentRange(null)}
            onSubmit={(comment) => {
              review.onAddComment({
                startLine: commentRange.startLine,
                endLine: commentRange.endLine,
                side: "new",
                codeSnippet: commentRange.snippet,
                comment,
              });
              setCommentRange(null);
            }}
          />
        </EditorCommentZone>
      )}
      <div
        className="relative min-h-0 flex-1"
        onMouseLeave={() => setHoverGutter(null)}
      >
        <div ref={host} onContextMenu={keepContextMenu} data-testid="side-file-editor-host" className="h-full w-full" />
        {review && hoverGutter && (
          <button
            type="button"
            data-testid="editor-line-comment-trigger"
            aria-label={t("ide_side_panel.file_comments.add_line_aria")}
            title={t("ide_side_panel.file_comments.add_line_title")}
            style={{ top: hoverGutter.top, left: hoverGutter.left }}
            onClick={() => {
              const editor = editorRef.current;
              const model = editor?.getModel();
              const sel = editor?.getSelection();
              let startLine = hoverGutter.line;
              let endLine = hoverGutter.line;
              if (sel && !sel.isEmpty() && hoverGutter.line >= sel.startLineNumber && hoverGutter.line <= sel.endLineNumber) {
                startLine = sel.startLineNumber;
                endLine = sel.endLineNumber;
              }
              const snippetLines: string[] = [];
              const rawLines: string[] = [];
              if (model) {
                const max = Math.min(endLine, startLine + 11);
                for (let n = startLine; n <= max; n++) {
                  const content = model.getLineContent(n);
                  snippetLines.push(`${n} | ${content}`);
                  rawLines.push(content);
                }
              }
              setHoverGutter(null);
              setCommentRange({ startLine, endLine, snippet: snippetLines.join("\n"), rawCode: rawLines.join("\n") });
            }}
            className="absolute z-10 inline-flex h-[19px] w-[19px] items-center justify-center rounded-[5px] bg-[#1f6feb] text-white shadow-sm transition-transform hover:scale-110 hover:bg-[#388bfd] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#388bfd]"
          >
            <Plus className="h-3 w-3 stroke-[2.75]" aria-hidden />
          </button>
        )}
      </div>
    </div>
  );
}

function BarButton({
  children,
  onClick,
  disabled,
  primary,
}: {
  children: string;
  onClick: () => void;
  disabled?: boolean;
  primary?: boolean;
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={cn(
        "rounded-md border border-border px-2 py-0.5 text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50",
        primary ? "bg-secondary text-foreground hover:bg-secondary/70" : "text-foreground hover:bg-secondary",
      )}
    >
      {children}
    </button>
  );
}
