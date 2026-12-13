import { usePanelWorkspace } from "@/store/ideChat";
import { Suspense, lazy, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, FileCode2, FolderOpen, Loader2, RefreshCw } from "lucide-react";

import { CodeBlock } from "@/components/docs/CodeBlock";
import { MediaViewer, Notice, OpenExternallyButton } from "@/components/agentic/editor/FileViewers";
import { viewKindOf, type ViewKind } from "@/components/agentic/editor/fileKinds";
import { loadTextFile, openOutsideFile, type LineEnding, type OpenedPath } from "@/components/agentic/editor/editorApi";
import { DiffView, type DiffReviewConfig } from "@/components/agentic/sidePanel/explorer/DiffView";
import { resolveActiveComposerTarget } from "@/components/agentic/sidePanel/browser/browserAnnotations";
import { normalizeCommentFileKey, NO_FILE_COMMENTS, useFileCommentsStore } from "./fileComments";
import { fetchFileDiff, fetchFolderFileDiff, type FileDiff } from "@/components/agentic/sidePanel/explorer/explorerApi";
import { FileTypeIcon } from "@/components/agentic/sidePanel/explorer/FileTypeIcon";
import { DiffStat } from "@/components/agentic/threads/ThreadDiff";
import { resolveChatPath } from "@/components/agentic/threads/openPathBeside";
import { fill, useT } from "@/i18n";
import { openLocalPath } from "@/lib/openLocalPath";
import { cn } from "@/lib/utils";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { absoluteFilePath, useSideFileStore, type SideFile } from "@/store/sideFile";
import { editHunks, expandFullFileHunks } from "./editHunks";
import { discardDraft } from "./fileDrafts";
import type { SavedFile } from "./FileEditor";

// The editor engine is several megabytes: it loads the first time a file opens here.
const FileEditor = lazy(() => import("./FileEditor"));

/** Highlighting a very long file would stall the panel; past this it reads as plain text. */
const HIGHLIGHT_MAX_CHARS = 200_000;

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

type Loaded =
  | { state: "loading" }
  /** The text as the disk holds it, with what a save needs to write it back unchanged. */
  | { state: "ready"; text: string; path: string; version: string; encoding: string; eol: LineEnding }
  /** A picture, PDF, sound or video, shown as itself from the granted path. */
  | { state: "media"; kind: Exclude<ViewKind, "document">; path: string }
  | { state: "directory"; listing: OpenedPath }
  | { state: "binary" | "too_large" | "unavailable" | "no_workspace" };

function isAbsolutePath(path: string): boolean {
  return /^(?:[a-z]:[\\/]|[\\/]|~(?:[\\/]|$))/i.test(path.trim());
}

function isInsideFolder(absolute: string, folder: string): boolean {
  const clean = absolute.trim().replace(/\\/g, "/").replace(/\/+$/, "");
  const root = folder.trim().replace(/\\/g, "/").replace(/\/+$/, "");
  if (!clean || !root) return false;
  const fold = /^[a-z]:\//i.test(clean) || /^[a-z]:\//i.test(root);
  return (fold ? clean.toLowerCase() : clean).startsWith(`${fold ? root.toLowerCase() : root}/`);
}

async function loadGitDiff(
  workspaceId: string,
  grantedPath: string | null,
  absolute: string,
  file: SideFile,
): Promise<FileDiff | null> {
  const options = { commits: file.commits, sinceMs: file.sinceMs };
  const matchingFolder = [file.folder, ...(file.folders ?? [])].find((root) => root && isInsideFolder(absolute, root));
  try {
    let diff: FileDiff;
    if (grantedPath && !isAbsolutePath(grantedPath)) {
      diff = await fetchFileDiff(workspaceId, grantedPath, options);
    } else if (matchingFolder) {
      diff = await fetchFolderFileDiff(matchingFolder, absolute, options);
    } else {
      return null;
    }
    return diff.hunks.length > 0 ? diff : null;
  } catch {
    return null; // Git diff is best-effort; outside files or non-git folders open as plain files.
  }
}

function findLineInText(text: string, needle: string): number {
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  const exact = lines.indexOf(needle);
  if (exact >= 0) return exact + 1;
  const trimmed = needle.trim();
  if (trimmed) {
    const loose = lines.findIndex((candidate) => candidate.trim() === trimmed);
    if (loose >= 0) return loose + 1;
  }
  return 1;
}

/**
 * The side panel's File tab: the file a thread's work log or answer pointed
 * at, read from disk as it is now, beside the conversation. When the file has
 * changes — either from the agent's editing tool calls or from git (working
 * tree or a commit the turn landed) — the tab opens on "Change", drawn the way
 * the Changes view draws a file, with the file's line numbers.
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
  const [manualView, setManualView] = useState<{ nonce: number; view: "file" | "change" } | null>(null);
  const [editTarget, setEditTarget] = useState<{ nonce: number; line: number; focusSeq: number } | null>(null);
  const [reload, setReload] = useState(0);
  const bodyRef = useRef<HTMLDivElement | null>(null);
  const scrolledKeyRef = useRef<string | null>(null);

  const requested = file ? absoluteFilePath(file.path, file.folder) : "";
  const loadKey = JSON.stringify([nonce, workspaceId, reload]);
  const [result, setResult] = useState<{ key: string; loaded: Loaded; absolute: string; gitDiff: FileDiff | null } | null>(null);
  const loaded: Loaded = result?.key === loadKey ? result.loaded : { state: "loading" };
  const absolute = result?.key === loadKey ? result.absolute : requested;
  const gitDiff = result?.key === loadKey ? result.gitDiff : null;
  useEffect(() => {
    if (!file || !requested) return;
    let cancelled = false;
    const finish = (loaded: Loaded, absolute = requested, gitDiff: FileDiff | null = null) => {
      if (!cancelled) setResult({ key: loadKey, loaded, absolute, gitDiff });
    };
    if (!workspaceId) { finish({ state: "no_workspace" }); return; }
    const shouldLookupGitDiff = Boolean(
      (file.fromChat || file.lookupGitDiff) && (!file.diff?.length || file.preferGitDiff),
    );
    void (async () => {
      try {
        const { target: granted, absolute } = file.fromChat
          ? await resolveChatPath(workspaceId, file.path, file.folder, file.folders)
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
        const [text, diskDiff] = await Promise.all([
          loadTextFile(workspaceId, granted.path),
          shouldLookupGitDiff ? loadGitDiff(workspaceId, granted.path, absolute, file) : Promise.resolve(null),
        ]);
        if (text.binary) finish({ state: "binary" }, absolute, diskDiff);
        else if (text.too_large || text.text === null) finish({ state: "too_large" }, absolute, diskDiff);
        else finish({ state: "ready", text: text.text, path: granted.path, version: text.version, encoding: text.encoding, eol: text.eol }, absolute, diskDiff);
      } catch {
        // A deleted file cannot be read from disk, but git still holds its deletion diff.
        const deletedDiff = shouldLookupGitDiff ? await loadGitDiff(workspaceId, null, requested, file) : null;
        finish({ state: "unavailable" }, requested, deletedDiff);
      }
    })();
    return () => { cancelled = true; };
  }, [file, requested, workspaceId, loadKey]);

  // A save reached the disk: the tab's copy follows, so flipping views and back reads what was saved.
  const saved = (done: SavedFile) => setResult((current) => current?.key === loadKey && current.loaded.state === "ready"
    ? { ...current, loaded: { ...current.loaded, ...done } } : current);
  // Reading the disk again drops the unsaved text the editor kept for this file.
  const readAgain = () => {
    if (workspaceId && loaded.state === "ready") discardDraft(workspaceId, loaded.path);
    setReload((value) => value + 1);
  };

  const hasToolDiff = Boolean(file?.diff?.length);
  const hasGitDiff = Boolean(gitDiff?.hunks.length);
  const useGitDiff = hasGitDiff && (Boolean(file?.preferGitDiff) || !hasToolDiff);
  const hasChange = hasToolDiff || hasGitDiff;
  const changes = useMemo(() => file?.diff ?? [], [file?.diff]);
  const sameFile = new Set(changes.map((change) => change.path.trim().replace(/\\/g, "/").toLowerCase())).size <= 1;
  // Open directly in the live Monaco editor (with inline red/green diff overlays) whenever the file
  // is readable; only fall back to the standalone Change view when the file is deleted/unreadable.
  const defaultView: "file" | "change" = hasChange && (loaded.state === "unavailable" || !sameFile) ? "change" : "file";
  const chosenView = manualView?.nonce === nonce ? manualView.view : defaultView;
  const shown = chosenView === "change" && hasChange ? "change" : "file";
  const readyText = loaded.state === "ready" ? loaded.text : null;
  const activeTarget = resolveActiveComposerTarget();
  const targetComments = useFileCommentsStore((state) => (activeTarget ? state.byTarget[activeTarget] ?? NO_FILE_COMMENTS : NO_FILE_COMMENTS));
  const displayPath = useMemo(() => {
    const cleanAbs = absolute.replace(/\\/g, "/");
    const root = (file?.folder ?? "").trim().replace(/\\/g, "/").replace(/\/+$/, "");
    if (root && isInsideFolder(cleanAbs, root)) return cleanAbs.slice(root.length + 1);
    return file?.path || cleanAbs;
  }, [absolute, file?.folder, file?.path]);
  const buildReviewConfig = (targetPath: string, targetDisplayPath: string): DiffReviewConfig | undefined => {
    if (!file) return undefined;
    const key = normalizeCommentFileKey(targetPath);
    const displayKey = normalizeCommentFileKey(targetDisplayPath);
    const comments = targetComments.filter(
      (item) => normalizeCommentFileKey(item.filePath) === key || normalizeCommentFileKey(item.displayPath) === displayKey,
    );
    return {
      displayPath: targetDisplayPath,
      comments,
      onAddComment: (input) => {
        const target = resolveActiveComposerTarget();
        if (!target) return;
        useFileCommentsStore.getState().addComment(target, {
          filePath: targetPath,
          displayPath: targetDisplayPath,
          folder: file.folder,
          ...input,
        });
      },
      onUpdateComment: (commentId, comment) => {
        const target = resolveActiveComposerTarget();
        if (target) useFileCommentsStore.getState().updateComment(target, commentId, comment);
      },
      onRemoveComment: (commentId) => {
        const target = resolveActiveComposerTarget();
        if (target) useFileCommentsStore.getState().removeComment(target, commentId);
      },
    };
  };
  const reviewConfig: DiffReviewConfig | undefined = useMemo(
    () => buildReviewConfig(absolute || file?.path || "", displayPath),
    [file, absolute, displayPath, targetComments],
  );
  const activeEditTarget = editTarget?.nonce === nonce ? editTarget : null;
  const handleEditLine = loaded.state === "ready" && workspaceId
    ? ({ lineNo, text }: { lineNo: number | null; text: string }) => {
        const targetLine = lineNo && lineNo > 0 ? lineNo : findLineInText(loaded.text, text);
        setEditTarget((prev) => ({ nonce, line: targetLine, focusSeq: (prev?.focusSeq ?? 0) + 1 }));
        setManualView({ nonce, view: "file" });
      }
    : undefined;
  const gitDisplayHunks = useMemo(
    () => (useGitDiff && gitDiff ? (readyText !== null ? expandFullFileHunks(gitDiff.hunks, readyText) : gitDiff.hunks) : null),
    [useGitDiff, gitDiff, readyText],
  );
  const toolRawHunks = useMemo(
    () => (!useGitDiff && sameFile && readyText !== null && changes.length
      ? changes.flatMap((change) => editHunks(change, readyText))
      : null),
    [useGitDiff, sameFile, readyText, changes],
  );
  const toolFullHunks = useMemo(
    () => (toolRawHunks && readyText !== null ? expandFullFileHunks(toolRawHunks, readyText) : null),
    [toolRawHunks, readyText],
  );
  const editorDiffHunks = useGitDiff ? (gitDiff?.hunks ?? null) : toolRawHunks;
  const toolExpanded = Boolean(toolFullHunks && toolFullHunks.length === 1 && toolFullHunks[0].header === "");
  const changeScrollKey = JSON.stringify([loadKey, readyText !== null, useGitDiff, file?.line ?? null]);

  useLayoutEffect(() => {
    if (shown !== "change") {
      scrolledKeyRef.current = null;
      return;
    }
    const body = bodyRef.current;
    if (!body || scrolledKeyRef.current === changeScrollKey) return;
    const target = (file?.line ? body.querySelector<HTMLElement>(`[data-new-line="${file.line}"]`) : null)
      ?? body.querySelector<HTMLElement>('[data-first-change="true"]');
    if (!target) return;
    scrolledKeyRef.current = changeScrollKey;
    const offset = target.getBoundingClientRect().top - body.getBoundingClientRect().top + body.scrollTop;
    body.scrollTop = Math.max(0, offset - Math.round(body.clientHeight * 0.25));
  }, [shown, changeScrollKey, file?.line, gitDisplayHunks, toolFullHunks]);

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
  const added = useGitDiff ? (gitDiff?.added ?? 0) : hasToolDiff ? changes.reduce((sum, change) => sum + change.added, 0) : 0;
  const removed = useGitDiff ? (gitDiff?.removed ?? 0) : hasToolDiff ? changes.reduce((sum, change) => sum + change.removed, 0) : 0;
  const setView = (next: "file" | "change") => setManualView({ nonce, view: next });
  const language = loaded.state === "ready" && loaded.text.length <= HIGHLIGHT_MAX_CHARS ? fileLanguage(name) : "";
  const tabButton = (id: "file" | "change", label: string) => <button type="button" role="tab" aria-selected={shown === id}
    onClick={() => setView(id)}
    className={cn("rounded-md px-2 py-0.5 text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
      shown === id ? "bg-secondary text-foreground" : "text-muted-foreground hover:text-foreground")}>{label}</button>;

  return <section data-testid="side-file-tab" aria-label={t("ide_side_panel.tabs.file")} className="flex h-full min-h-0 flex-col">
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
        {(activeEditTarget?.line ?? file.line) && shown === "file" && <span className="ml-1.5 shrink-0 text-muted-foreground" data-testid="side-file-line">L{activeEditTarget?.line ?? file.line}</span>}
      </span>
      {hasChange && <DiffStat added={added} removed={removed} />}
      {hasChange && <div role="tablist" aria-label={t("ide_side_panel.file.views")} className="flex shrink-0 items-center gap-0.5">
        {tabButton("file", t("ide_side_panel.file.view_file"))}
        {tabButton("change", t("ide_side_panel.file.view_change"))}
      </div>}
      <button type="button" aria-label={t("ide_side_panel.file.reload")} title={t("ide_side_panel.file.reload")}
        onClick={readAgain}
        className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
        <RefreshCw aria-hidden className="h-3.5 w-3.5" />
      </button>
    </header>
    <div ref={bodyRef} className="min-h-0 flex-1 overflow-auto scrollbar-jarvis" data-testid="side-file-body" data-view={shown}>
      {shown === "change"
        ? <div data-testid="side-file-change">
          {useGitDiff && gitDiff && gitDisplayHunks
            ? <>
              <DiffView hunks={gitDisplayHunks} review={reviewConfig} onEditLine={handleEditLine} />
              {gitDiff.truncated && <p className="border-t border-border px-3 py-2 text-xs text-muted-foreground">
                {t("ide_side_panel.explorer.truncated")}
              </p>}
            </>
            : toolExpanded && toolFullHunks
              ? <>
                <DiffView hunks={toolFullHunks} review={reviewConfig} onEditLine={handleEditLine} />
                {changes.some((change) => change.truncated > 0) && <p className="border-t border-border px-3 py-2 text-xs text-muted-foreground">
                  {fill(t("ide_side_panel.file.change_truncated"), { count: String(changes.reduce((sum, change) => sum + change.truncated, 0)) })}
                </p>}
              </>
              : changes.map((change, index) => <div key={`${change.path}:${index}`}>
                {/* One edit names one file; a patch over several names each above its lines. */}
                {!sameFile && <div className="border-b border-border px-3 py-1.5 font-mono text-xs text-muted-foreground">{change.path}</div>}
                <DiffView
                  hunks={editHunks(change, sameFile && loaded.state === "ready" ? loaded.text : null)}
                  review={sameFile ? reviewConfig : buildReviewConfig(absoluteFilePath(change.path, file.folder), change.path)}
                  onEditLine={sameFile ? handleEditLine : undefined}
                />
                {change.truncated > 0 && <p className="border-t border-border px-3 py-2 text-xs text-muted-foreground">
                  {fill(t("ide_side_panel.file.change_truncated"), { count: String(change.truncated) })}
                </p>}
              </div>)}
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
            ? <Suspense fallback={<div data-testid="side-file-text" className="select-text [&_.code-block-body]:text-xs [&_.code-block-body]:leading-5 [&_pre]:text-xs [&_pre]:leading-5 [&_pre]:whitespace-pre-wrap [&_pre]:[overflow-wrap:anywhere]">
              <CodeBlock language={language} code={loaded.text} chrome={false} markLine={file.line} />
            </div>}>
              <FileEditor key={loaded.path} workspaceId={workspaceId} path={loaded.path} text={loaded.text}
                version={loaded.version} encoding={loaded.encoding} eol={loaded.eol}
                line={activeEditTarget?.line ?? file.line} focusSeq={activeEditTarget?.focusSeq}
                diffHunks={editorDiffHunks}
                onSaved={saved} onReload={readAgain} review={reviewConfig ? { displayPath, onAddComment: reviewConfig.onAddComment } : undefined} />
            </Suspense>
            : <Notice message={loaded.state === "unavailable" && named
              // A bare name was looked for in the thread's folder and the home folder, and is in neither.
              ? fill(t("ide_side_panel.file.not_found"), { file: name, folder: file.folder.replace(/[\\/]+$/, "").split(/[\\/]/).pop() ?? "" })
              : t(`ide_side_panel.file.${loaded.state === "media" ? "unavailable" : loaded.state}`)}>
              {/* A file this panel cannot read (a program, an archive) opens on the computer. */}
              {loaded.state === "binary" && <OpenExternallyButton onClick={() => void openLocalPath(absolute)} />}
              {hasChange && <button type="button" onClick={() => setView("change")}
                className="rounded-md border border-border px-3 py-1 text-sm text-foreground hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                {t("ide_side_panel.file.show_change")}
              </button>}
            </Notice>}
    </div>
  </section>;
}
