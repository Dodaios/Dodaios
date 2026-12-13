import { useEffect, useLayoutEffect, useMemo, useRef, useState, type MouseEvent } from "react";
import { Plus } from "lucide-react";

import { SaveConflictError, saveTextFile, type LineEnding } from "@/components/agentic/editor/editorApi";
import { languageFor } from "@/components/agentic/editor/editorModels";
import { EDITOR_OPTIONS, applyTheme, monaco } from "@/components/agentic/editor/monacoRuntime";
import type { DiffHunk } from "@/components/agentic/sidePanel/explorer/explorerApi";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { extractEditorDiff } from "./editHunks";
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

/**
 * The File tab's editor: the file as text that can be changed and saved
 * (Ctrl/Cmd+S or the Save button), on the same engine as the code editor.
 *
 * A save names the disk version the text was based on, so a file an agent
 * changed in the meantime is never overwritten by accident: the person is
 * asked whether to overwrite it or to read the disk's text instead.
 */
export default function FileEditor({
  workspaceId,
  path,
  text,
  version,
  encoding,
  eol,
  line,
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
  const host = useRef<HTMLDivElement>(null);
  const editorRef = useRef<monaco.editor.IStandaloneCodeEditor | null>(null);
  const diffDecorationsRef = useRef<monaco.editor.IEditorDecorationsCollection | null>(null);
  const diffZoneIdsRef = useRef<string[]>([]);
  const diffZoneNodesRef = useRef<HTMLDivElement[]>([]);
  const scrolledToDiffRef = useRef(false);
  const diffOverlay = useMemo(
    () => (diffHunks && diffHunks.length > 0 ? extractEditorDiff(diffHunks) : null),
    [diffHunks],
  );
  // What the disk held when this text was read or last saved.
  const base = useRef({ text, version, encoding });
  // The model's version id at that point: dirty is "different from it", so undo clears the mark.
  const savedId = useRef(0);
  const diskVersion = useRef<string | null>(null);
  const saving = useRef(false);
  const callbacks = useRef({ onSaved });
  callbacks.current = { onSaved };
  const [dirty, setDirty] = useState(false);
  const [status, setStatus] = useState<Status>("idle");
  const [error, setError] = useState("");
  const [hoverGutter, setHoverGutter] = useState<{ line: number; top: number; left: number } | null>(null);
  const [commentRange, setCommentRange] = useState<{ startLine: number; endLine: number; snippet: string; rawCode: string } | null>(null);
  const save = useRef<(overwrite?: boolean) => Promise<void>>(async () => {});

  save.current = async (overwrite = false) => {
    const model = editorRef.current?.getModel();
    if (!model || saving.current) return;
    saving.current = true;
    setStatus("saving");
    const sent = model.getAlternativeVersionId();
    const value = model.getValue();
    try {
      const saved = await saveTextFile(workspaceId, {
        path,
        text: value,
        expectedVersion: overwrite ? diskVersion.current : base.current.version,
        encoding: base.current.encoding,
        // Overwriting a file that was deleted meanwhile writes it again.
        create: overwrite && diskVersion.current === null,
      });
      base.current = { text: value, version: saved.version, encoding: saved.encoding };
      savedId.current = sent;
      diskVersion.current = null;
      setDirty(model.getAlternativeVersionId() !== sent);
      if (model.getAlternativeVersionId() === sent) discardDraft(workspaceId, path);
      setStatus("idle");
      callbacks.current.onSaved({ text: value, version: saved.version, encoding: saved.encoding, eol: saved.eol });
    } catch (failure) {
      if (failure instanceof SaveConflictError) {
        diskVersion.current = failure.currentVersion;
        setStatus("conflict");
      } else {
        setError((failure as Error).message);
        setStatus("error");
      }
    } finally {
      saving.current = false;
    }
  };

  // Follow the app's light/dark switch, as the code editor does.
  useLayoutEffect(() => {
    const root = document.documentElement;
    const sync = () => applyTheme(root.classList.contains("dark"));
    sync();
    const observer = new MutationObserver(sync);
    observer.observe(root, { attributes: true, attributeFilter: ["class", "style"] });
    return () => observer.disconnect();
  }, []);

  useLayoutEffect(() => {
    if (!host.current) return;
    applyTheme(document.documentElement.classList.contains("dark"));
    const model = monaco.editor.createModel(
      text,
      languageFor(path),
      monaco.Uri.from({ scheme: "jarvis-side-file", path: `/${encodeURIComponent(workspaceId)}/${path}` }),
    );
    // Text without a line break says nothing about its line ending; set it
    // before the saved marker is taken so a fresh load is never dirty.
    model.setEOL(eol === "\r\n" ? monaco.editor.EndOfLineSequence.CRLF : monaco.editor.EndOfLineSequence.LF);
    savedId.current = model.getAlternativeVersionId();

    const draft = getDraft(workspaceId, path);
    if (draft && draft.text !== text) {
      model.pushEditOperations([], [{ range: model.getFullModelRange(), text: draft.text }], () => null);
      model.pushStackElement();
      // The disk moved on while the edits waited: they are not based on what is there now.
      if (draft.version !== version) {
        diskVersion.current = version;
        setStatus("conflict");
      }
    }
    const track = () => {
      const changed = model.getAlternativeVersionId() !== savedId.current;
      setDirty(changed);
      if (changed) setDraft(workspaceId, path, { text: model.getValue(), version: base.current.version });
      else discardDraft(workspaceId, path);
    };
    track();
    const listener = model.onDidChangeContent(track);

    const editor = monaco.editor.create(host.current, {
      ...EDITOR_OPTIONS,
      model,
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
    const scrollListener = editor.onDidScrollChange(() => setHoverGutter(null));
    if (line && line > 0) {
      const target = Math.min(line, model.getLineCount());
      editor.setPosition({ lineNumber: target, column: 1 });
      editor.revealLineInCenter(target);
      scrolledToDiffRef.current = true;
    }
    if (focusSeq) {
      editor.focus();
      requestAnimationFrame(() => editorRef.current?.focus());
    }
    const layoutListener = editor.onDidLayoutChange((info) => {
      const padLeft = `${Math.max(16, info.contentLeft)}px`;
      for (const node of diffZoneNodesRef.current) {
        node.style.paddingLeft = padLeft;
      }
    });
    return () => {
      layoutListener.dispose();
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
      listener.dispose();
      editor.dispose();
      model.dispose();
      editorRef.current = null;
    };
    // The editor is built once for the text it was given; a save keeps it, a reload remounts it.
  }, []);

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

    if (!scrolledToDiffRef.current && diffOverlay?.firstChangedLine) {
      const target = Math.min(maxLine, Math.max(1, diffOverlay.firstChangedLine));
      editor.setPosition({ lineNumber: target, column: 1 });
      editor.revealLineInCenter(target);
      scrolledToDiffRef.current = true;
    }
  }, [diffOverlay]);

  useEffect(() => {
    const editor = editorRef.current;
    const model = editor?.getModel();
    if (!editor || !model || !focusSeq) return;
    if (line && line > 0) {
      const target = Math.min(line, model.getLineCount());
      editor.setPosition({ lineNumber: target, column: 1 });
      editor.revealLineInCenter(target);
    }
    editor.focus();
    requestAnimationFrame(() => editorRef.current?.focus());
  }, [focusSeq, line]);

  const showBar = dirty || status !== "idle";
  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="side-file-editor">
      {showBar && (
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
      {commentRange && review && (
        <div className="shrink-0 border-b border-border/60 bg-background/80 py-1">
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
        </div>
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
