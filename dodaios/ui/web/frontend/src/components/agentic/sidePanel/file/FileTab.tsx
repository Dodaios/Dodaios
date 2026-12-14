import { usePanelWorkspace } from "@/store/ideChat";
import { Suspense, lazy, useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft, FileCode2, FolderOpen, Loader2, RefreshCw } from "lucide-react";

import { CodeBlock } from "@/components/docs/CodeBlock";
import { lineFromHash, MediaViewer, Notice, OpenExternallyButton, resolveRelative } from "@/components/agentic/editor/FileViewers";
import { MarkdownDocument } from "@/components/agentic/editor/MarkdownDocument";
import { renderKindOf, viewKindOf, type ViewKind } from "@/components/agentic/editor/fileKinds";
import { loadTextFile, openOutsideFile, type LineEnding, type OpenedPath } from "@/components/agentic/editor/editorApi";
import { DiffView } from "@/components/agentic/sidePanel/explorer/DiffView";
import { FileTypeIcon } from "@/components/agentic/sidePanel/explorer/FileTypeIcon";
import { DiffStat } from "@/components/agentic/threads/ThreadDiff";
import { resolveChatPath } from "@/components/agentic/threads/openPathBeside";
import { fill, useT } from "@/i18n";
import { workspaceFileUrl } from "@/lib/agenticIdeApi";
import { openLocalPath } from "@/lib/openLocalPath";
import { cn } from "@/lib/utils";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { absoluteFilePath, useSideFileStore } from "@/store/sideFile";
import { editHunks } from "./editHunks";
import { discardDraft, getDraft } from "./fileDrafts";
import type { SavedFile } from "./FileEditor";
import { HtmlStaticPreview } from "./HtmlStaticPreview";

// The editor engine is several megabytes: it loads the first time a file opens here.
const FileEditor = lazy(() => import("./FileEditor"));

/** Highlighting a very long file would stall the panel; past this it reads as plain text. */
const HIGHLIGHT_MAX_CHARS = 200_000;

/** Width at which Split mode lays source and preview side by side instead of stacked. */
const SPLIT_HORIZONTAL_MIN_PX = 640;

const LANGUAGE_BY_EXTENSION: Record<string, string> = {
  py: "python", pyi: "python", ts: "typescript", mts: "typescript", cts: "typescript", tsx: "tsx",
  js: "javascript", mjs: "javascript", cjs: "javascript", jsx: "jsx", json: "json", jsonc: "json",
  yaml: "yaml", yml: "yaml", toml: "toml", ini: "ini", cfg: "ini", xml: "xml", svg: "xml",
  html: "html", htm: "html", css: "css", rs: "rust", go: "go", java: "java", c: "c", h: "c",
  cpp: "cpp", cc: "cpp", cxx: "cpp", hpp: "cpp", cs: "csharp", kt: "kotlin", swift: "swift",
  sql: "sql", md: "markdown", markdown: "markdown", sh: "bash", bash: "bash", zsh: "bash",
  ps1: "powershell", psm1: "powershell", diff: "diff", patch: "diff",
};

/** The highlighter's language for a file name; "" reads it as plain text. */
export function fileLanguage(path: string): string {
  const name = path.split(/[\\/]/).pop() ?? "";
  const dot = name.lastIndexOf(".");
  return dot > 0 ? LANGUAGE_BY_EXTENSION[name.slice(dot + 1).toLowerCase()] ?? "" : "";
}

type SideFileView = "file" | "change" | "preview" | "split";

type Loaded =
  | { state: "loading" }
  /** The text as the disk holds it, with what a save needs to write it back unchanged. */
  | { state: "ready"; text: string; path: string; version: string; encoding: string; eol: LineEnding }
  /** A picture, PDF, sound or video, shown as itself from the granted path. */
  | { state: "media"; kind: Exclude<ViewKind, "document">; path: string }
  | { state: "directory"; listing: OpenedPath }
  | { state: "binary" | "too_large" | "unavailable" | "no_workspace" };

/**
 * The side panel's File tab: the file a thread's work log pointed at, read
 * from disk as it is now, beside the conversation. When the click came from
 * an edit, the tab opens on "Change": what that edit did, drawn the way the
 * Changes view draws a file, with the file's line numbers. Markdown files open
 * rendered by default with instant Preview, Split and Source switching.
 *
 * The file is read through the code editor's own route. A path outside the
 * workspace is granted first, the same way a modifier-click on a terminal
 * path grants it: only this deliberate click opens a file outside the folder.
 */
export function FileTab() {
  const t = useT();
  const file = useSideFileStore((state) => state.file);
  const nonce = useSideFileStore((state) => state.nonce);
  const chatWorkspace = usePanelWorkspace()?.id ?? null;
  const activeWorkspace = useIdeProjectsStore((state) => state.activeWorkspaceId);
  const workspaceId = chatWorkspace ?? activeWorkspace;
  const [view, setView] = useState<SideFileView>("file");
  const [reload, setReload] = useState(0);
  const [jumpLine, setJumpLine] = useState<number | undefined>(undefined);
  const [draftState, setDraftState] = useState<{ key: string; text: string } | null>(null);
  const splitHostRef = useRef<HTMLDivElement>(null);
  const [splitWide, setSplitWide] = useState(false);

  // A click on an edit shows what it changed; a bare click on Markdown opens its preview;
  // a line reference (`README.md:42`) opens the source directly at that line.
  const clickedEdit = Boolean(file?.diff?.length);
  const askedPreview = Boolean(file?.preview);
  const requestedIsMarkdown = Boolean(file && renderKindOf(file.path) === "markdown");
  useEffect(() => {
    setJumpLine(undefined);
    setView(
      clickedEdit
        ? "change"
        : file?.line
          ? "file"
          : askedPreview || requestedIsMarkdown
            ? "preview"
            : "file",
    );
  }, [nonce, clickedEdit, askedPreview, requestedIsMarkdown, file?.line]);

  const requested = file ? absoluteFilePath(file.path, file.folder) : "";
  const loadKey = JSON.stringify([nonce, workspaceId, reload]);
  const [result, setResult] = useState<{ key: string; loaded: Loaded; absolute: string } | null>(null);
  const loaded: Loaded = result?.key === loadKey ? result.loaded : { state: "loading" };
  const absolute = result?.key === loadKey ? result.absolute : requested;
  useEffect(() => {
    if (!file || !requested) return;
    let cancelled = false;
    const finish = (loaded: Loaded, absolute = requested) => {
      if (!cancelled) setResult({ key: loadKey, loaded, absolute });
    };
    if (!workspaceId) { finish({ state: "no_workspace" }); return; }
    void (async () => {
      try {
        const { target: granted, absolute } = file.fromChat
          ? await resolveChatPath(workspaceId, file.path, file.folder)
          : { target: await openOutsideFile(workspaceId, requested), absolute: requested };
        if (cancelled) return;
        if (granted.kind === "directory") {
          finish(file.fromChat ? { state: "directory", listing: granted } : { state: "unavailable" }, absolute);
          return;
        }
        const media = viewKindOf(granted.path.toLowerCase());
        if (media && media !== "document") {
          finish({ state: "media", kind: media, path: granted.path }, absolute);
          return;
        }
        const text = await loadTextFile(workspaceId, granted.path);
        if (text.binary) finish({ state: "binary" }, absolute);
        else if (text.too_large || text.text === null) finish({ state: "too_large" }, absolute);
        else finish({ state: "ready", text: text.text, path: granted.path, version: text.version, encoding: text.encoding, eol: text.eol }, absolute);
      } catch {
        finish({ state: "unavailable" });
      }
    })();
    return () => { cancelled = true; };
  }, [file, requested, workspaceId, loadKey]);

  // Adapt Split mode orientation to the side panel's actual width.
  useEffect(() => {
    const node = splitHostRef.current;
    if (!node || typeof ResizeObserver === "undefined") return;
    const measure = () => setSplitWide(node.clientWidth >= SPLIT_HORIZONTAL_MIN_PX);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, [view, loaded.state]);

  // A save reached the disk: the tab's copy follows, so flipping views and back reads what was saved.
  const saved = useCallback((done: SavedFile) => {
    setDraftState({ key: loadKey, text: done.text });
    setResult((current) => current?.key === loadKey && current.loaded.state === "ready"
      ? { ...current, loaded: { ...current.loaded, ...done } } : current);
  }, [loadKey]);

  // Reading the disk again drops the unsaved text the editor kept for this file.
  const readAgain = useCallback(() => {
    if (workspaceId && loaded.state === "ready") discardDraft(workspaceId, loaded.path);
    setDraftState(null);
    setReload((value) => value + 1);
  }, [workspaceId, loaded]);

  const handleEditorChange = useCallback((next: string) => {
    setDraftState({ key: loadKey, text: next });
  }, [loadKey]);

  const resolveMarkdownImage = useCallback((src: string) => {
    if (!workspaceId || loaded.state !== "ready") return null;
    const target = resolveRelative(loaded.path, src);
    return target ? workspaceFileUrl(workspaceId, target) : null;
  }, [workspaceId, loaded]);

  const handleOpenMarkdownLink = useCallback((href: string) => {
    if (!file || loaded.state !== "ready") return;
    const cleanAbs = absolute.replace(/\\/g, "/").replace(/\/+$/, "") || absolute;
    const target = resolveRelative(cleanAbs, href);
    if (!target) return;
    const targetLine = lineFromHash(href);
    useSideFileStore.getState().show({
      path: target,
      folder: "",
      diff: null,
      fromChat: true,
      line: targetLine,
      parent: { ...file, path: absolute, folder: "" },
    });
  }, [file, loaded.state, absolute]);

  if (!file) {
    return <div data-testid="side-file-tab" className="h-full">
      <Notice message={t("ide_side_panel.file.empty")} />
    </div>;
  }

  // A path with no drive, no leading slash and no `~`: the answer named the file from some folder.
  const named = Boolean(file.folder) && !/^(?:[a-z]:[\\/]|[\\/]|~(?:[\\/]|$))/i.test(file.path.trim());
  const clean = absolute.replace(/\\/g, "/").replace(/\/+$/, "") || absolute;
  const cut = clean.lastIndexOf("/");
  const name = clean.slice(cut + 1) || clean;
  const folder = cut < 0 ? "" : clean.slice(0, cut + 1);
  const hasChange = Boolean(file.diff?.length);
  const changes = file.diff ?? [];
  const added = changes.reduce((sum, change) => sum + change.added, 0);
  const removed = changes.reduce((sum, change) => sum + change.removed, 0);
  const isMarkdown = renderKindOf(name) === "markdown";
  const hasHtmlPreview = askedPreview && /\.html?$/i.test(name);
  const hasPreview = isMarkdown || hasHtmlPreview;
  const hasSplit = isMarkdown;
  const shown: SideFileView =
    view === "change" && hasChange
      ? "change"
      : view === "split" && hasSplit
        ? "split"
        : view === "preview" && hasPreview
          ? "preview"
          : "file";
  const language = loaded.state === "ready" && loaded.text.length <= HIGHLIGHT_MAX_CHARS ? fileLanguage(name) : "";
  const effectiveLine = jumpLine ?? file.line;
  const liveMarkdownText =
    loaded.state === "ready"
      ? (draftState?.key === loadKey
        ? draftState.text
        : (workspaceId ? getDraft(workspaceId, loaded.path)?.text : undefined) ?? loaded.text)
      : "";
  const sideSyncKey = loaded.state === "ready" && workspaceId ? `side:${workspaceId}\u0000${loaded.path}` : undefined;

  const tabButton = (id: SideFileView, label: string) => <button type="button" role="tab" aria-selected={shown === id}
    onClick={() => setView(id)}
    className={cn("rounded-md px-2 py-0.5 text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
      shown === id ? "bg-secondary text-foreground" : "text-muted-foreground hover:text-foreground")}>{label}</button>;

  const renderSourceEditor = (syncKey?: string) => {
    if (loaded.state !== "ready" || !workspaceId) return null;
    return (
      <Suspense fallback={<div data-testid="side-file-text" className="select-text [&_.code-block-body]:text-xs [&_.code-block-body]:leading-5 [&_pre]:text-xs [&_pre]:leading-5 [&_pre]:whitespace-pre-wrap [&_pre]:[overflow-wrap:anywhere]">
        <CodeBlock language={language} code={loaded.text} chrome={false} markLine={effectiveLine} />
      </div>}>
        <FileEditor
          key={`${loaded.path}:${jumpLine ?? ""}`}
          workspaceId={workspaceId}
          path={loaded.path}
          text={loaded.text}
          version={loaded.version}
          encoding={loaded.encoding}
          eol={loaded.eol}
          line={effectiveLine}
          syncFileKey={syncKey}
          onChange={isMarkdown ? handleEditorChange : undefined}
          onSaved={saved}
          onReload={readAgain}
        />
      </Suspense>
    );
  };

  return <section
    data-testid="side-file-tab"
    aria-label={t("ide_side_panel.tabs.file")}
    className="flex h-full min-h-0 flex-col"
    onKeyDown={(event) => {
      if (!isMarkdown || event.altKey || !(event.ctrlKey || event.metaKey) || !event.shiftKey) return;
      if (event.key.toLowerCase() !== "v") return;
      event.preventDefault();
      event.stopPropagation();
      setView((current) => (current === "preview" ? "file" : "preview"));
    }}
  >
    <header className="flex items-center gap-2 border-b border-border px-3 py-2">
      {file.parent && <button type="button" aria-label={t("common.back")} title={file.parent.path}
        onClick={() => { if (file.parent) useSideFileStore.getState().show(file.parent); }}
        className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-secondary hover:text-foreground">
        <ArrowLeft aria-hidden className="h-3.5 w-3.5" />
      </button>}
      {loaded.state === "directory"
        ? <FolderOpen aria-hidden className="h-4 w-4 shrink-0 text-muted-foreground" />
        : <FileCode2 aria-hidden className="h-4 w-4 shrink-0 text-muted-foreground" />}
      <span className="flex min-w-0 flex-1 text-sm" title={absolute}>
        {/* The folder gives way first, cut from its left, so the name stays readable. */}
        {folder && <span dir="rtl" className="min-w-0 shrink-[999] truncate text-left text-muted-foreground"><bdi dir="ltr">{folder}</bdi></span>}
        <span className="min-w-0 max-w-full shrink-0 truncate font-medium text-foreground" data-testid="side-file-name">{name}</span>
        {effectiveLine && (shown === "file" || shown === "split") && <span className="ml-1.5 shrink-0 text-muted-foreground" data-testid="side-file-line">L{effectiveLine}</span>}
      </span>
      {shown === "change" && <DiffStat added={added} removed={removed} />}
      {(hasChange || hasPreview) && <div role="tablist" aria-label={t("ide_side_panel.file.views")} className="flex shrink-0 items-center gap-0.5">
        {hasPreview && tabButton("preview", t("ide_side_panel.file.view_preview"))}
        {hasSplit && tabButton("split", t("ide_side_panel.file.view_split"))}
        {tabButton("file", t(hasPreview ? "ide_side_panel.file.view_source" : "ide_side_panel.file.view_file"))}
        {hasChange && tabButton("change", t("ide_side_panel.file.view_change"))}
      </div>}
      <button type="button" aria-label={t("ide_side_panel.file.reload")} title={t("ide_side_panel.file.reload")}
        onClick={readAgain}
        className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
        <RefreshCw aria-hidden className="h-3.5 w-3.5" />
      </button>
    </header>
    <div className="min-h-0 flex-1 overflow-auto scrollbar-jarvis" data-testid="side-file-body" data-view={shown}>
      {shown === "change"
        ? <div data-testid="side-file-change">
          {changes.map((change, index) => <div key={`${change.path}:${index}`}>
            {/* One edit names one file; a patch over several names each above its lines. */}
            {changes.length > 1 && <div className="border-b border-border px-3 py-1.5 font-mono text-xs text-muted-foreground">{change.path}</div>}
            <DiffView hunks={editHunks(change, changes.length === 1 && loaded.state === "ready" ? loaded.text : null)} />
            {change.truncated > 0 && <p className="border-t border-border px-3 py-2 text-xs text-muted-foreground">
              {fill(t("ide_side_panel.file.change_truncated"), { count: String(change.truncated) })}
            </p>}
          </div>)}
        </div>
        : shown === "preview" && loaded.state === "ready"
          ? (isMarkdown
            ? <MarkdownDocument
              text={liveMarkdownText}
              compact
              testId="side-file-markdown"
              resolveImageUrl={resolveMarkdownImage}
              onOpenLink={handleOpenMarkdownLink}
              onJumpToLine={(targetLine) => {
                setJumpLine(targetLine);
                setView("file");
              }}
            />
            : <HtmlStaticPreview name={name} text={loaded.text} />)
        : shown === "split" && loaded.state === "ready" && workspaceId
          ? <div
            ref={splitHostRef}
            data-testid="side-file-split"
            className={cn("flex h-full min-h-0", splitWide ? "flex-row" : "flex-col")}
          >
            <div className={cn("min-h-0 min-w-0 flex-1", splitWide ? "border-r border-border" : "border-b border-border")}>
              {renderSourceEditor(sideSyncKey)}
            </div>
            <div className="min-h-0 min-w-0 flex-1">
              <MarkdownDocument
                text={liveMarkdownText}
                compact
                testId="side-file-markdown"
                syncFileKey={sideSyncKey}
                resolveImageUrl={resolveMarkdownImage}
                onOpenLink={handleOpenMarkdownLink}
                onJumpToLine={(targetLine) => setJumpLine(targetLine)}
              />
            </div>
          </div>
        : loaded.state === "loading"
          ? <div className="flex h-full items-center justify-center"><Loader2 aria-label={t("ide_side_panel.file.loading")} className="h-5 w-5 animate-spin text-muted-foreground" /></div>
          : loaded.state === "directory"
            ? <div data-testid="side-file-directory">
              {loaded.listing.error
                ? <Notice message={t("ide_side_panel.file.unavailable")} />
                : !loaded.listing.entries?.length
                  ? <Notice message={t("extensions.no_files")} />
                  : <ul>
                  {loaded.listing.entries?.map((entry) => <li key={entry.path}>
                    <button type="button" onClick={() => useSideFileStore.getState().show({
                      path: absoluteFilePath(entry.path, absolute), folder: "", diff: null, fromChat: true,
                      parent: { ...file, path: absolute, folder: "" },
                    })} className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-sm hover:bg-secondary focus-visible:outline focus-visible:outline-ring">
                      {entry.is_directory ? <FolderOpen aria-hidden className="h-4 w-4 shrink-0" /> : <FileTypeIcon path={entry.path} />}
                      <span className="truncate">{entry.name}</span>
                    </button>
                  </li>)}
                  {loaded.listing.truncated && <li className="px-3 py-2 text-xs text-muted-foreground">{t("ide_side_panel.explorer.truncated")}</li>}
                </ul>}
            </div>
          : loaded.state === "media" && workspaceId
            ? <MediaViewer kind={loaded.kind} workspaceId={workspaceId} path={loaded.path} onOpenExternally={() => void openLocalPath(absolute)} />
          : loaded.state === "ready" && workspaceId
            // The file opens as text that can be changed and saved. While the editor engine loads,
            // the same text reads highlighted; long lines wrap inside the panel.
            ? renderSourceEditor()
            : <Notice message={loaded.state === "unavailable" && named
              // A bare name was looked for in the thread's folder and the home folder, and is in neither.
              ? fill(t("ide_side_panel.file.not_found"), { file: name, folder: file.folder.replace(/[\\/]+$/, "").split(/[\\/]/).pop() ?? "" })
              : t(`ide_side_panel.file.${loaded.state === "media" ? "unavailable" : loaded.state}`)}>
              {/* A file this panel cannot show (a program, an archive, one past the size cap) opens on the computer. */}
              {(loaded.state === "binary" || loaded.state === "too_large") &&
                <OpenExternallyButton onClick={() => void openLocalPath(absolute)} />}
              {hasChange && <button type="button" onClick={() => setView("change")}
                className="rounded-md border border-border px-3 py-1 text-sm text-foreground hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                {t("ide_side_panel.file.show_change")}
              </button>}
            </Notice>}
    </div>
  </section>;
}
