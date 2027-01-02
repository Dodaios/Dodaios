import { Suspense, lazy, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, FileCode2, FolderOpen, Loader2, RefreshCw } from "lucide-react";

import { ExtractedPreview, lineFromHash, MediaViewer, Notice, OpenExternallyButton, resolveRelative } from "@/components/agentic/editor/FileViewers";
import { MarkdownDocument } from "@/components/agentic/editor/MarkdownDocument";
import { renderKindOf, viewKindOf, type ViewKind } from "@/components/agentic/editor/fileKinds";
import type { LineEnding, OpenedPath, TextFile } from "@/components/agentic/editor/editorApi";
import {
  FRESH_PREFETCH_MS,
  invalidateFileCache,
  isInsideFolderPath,
  loadFileEditor,
  loadGitDiffCached,
  loadTextFileCached,
  peekCachedDiff,
  peekCachedGrant,
  peekCachedTextFile,
  prefetchSideFile,
  preparedFileEditor,
  resolveGrantedPathCached,
  seedCachedTextFile,
  workspaceRelativePath,
} from "@/components/agentic/editor/filePrefetch";
import { DiffView, type DiffReviewConfig } from "@/components/agentic/sidePanel/explorer/DiffView";
import { resolveActiveComposerTarget } from "@/components/agentic/sidePanel/browser/browserAnnotations";
import { normalizeCommentFileKey, NO_FILE_COMMENTS, useFileCommentsStore } from "./fileComments";
import type { FileDiff } from "@/components/agentic/sidePanel/explorer/explorerApi";
import { FileTypeIcon } from "@/components/agentic/sidePanel/explorer/FileTypeIcon";
import { DiffStat } from "@/components/agentic/threads/ThreadDiff";
import { fill, useT } from "@/i18n";
import { workspaceFileUrl } from "@/lib/agenticIdeApi";
import { openLocalPath } from "@/lib/openLocalPath";
import { cn } from "@/lib/utils";
import { absoluteFilePath, useSideFileStore, type SideFile } from "@/store/sideFile";
import { editHunks, expandFullFileHunks, fileEditHunks } from "./editHunks";
import { discardDraft, getDraft } from "./fileDrafts";
import { QuickFileView } from "./QuickFileView";
import { useSideFileWorkspace } from "./sideFileWorkspace";
import type { SavedFile } from "./FileEditor";
import { HtmlStaticPreview } from "./HtmlStaticPreview";

// The editor engine is several megabytes: it loads lazily (and prewarms on hover/idle).
const LazyFileEditor = lazy(loadFileEditor);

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
  /** An Office document or e-book whose readable text is extracted by the server. */
  | { state: "document"; path: string }
  | { state: "directory"; listing: OpenedPath }
  | { state: "binary" | "too_large" | "unavailable" | "no_workspace" };

function loadedFromTextFile(grantedPath: string, text: TextFile): Loaded {
  if (text.binary) return { state: "binary" };
  if (text.too_large || text.text === null) return { state: "too_large" };
  return {
    state: "ready",
    text: text.text,
    path: grantedPath,
    version: text.version,
    encoding: text.encoding,
    eol: text.eol,
  };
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
 * Synchronously peek the warm hover/SWR cache so clicking a hovered or
 * recently-opened file renders immediately on frame 0 (0 ms) with zero spinner.
 */
function peekCachedSideResult(
  workspaceId: string | null,
  workspacePath: string | null,
  file: SideFile | null,
  requested: string,
  reload: number,
): { loaded: Loaded; absolute: string; gitDiff: FileDiff | null; textFresh: boolean; diffFresh: boolean } | null {
  if (!workspaceId || !file || !requested || reload > 0) return null;
  const now = Date.now();
  const fastRelative = !file.path.trim().endsWith("/") && !file.path.trim().endsWith("\\")
    ? workspaceRelativePath(requested, workspacePath)
    : null;
  const fastMedia = fastRelative ? viewKindOf(fastRelative.toLowerCase()) : null;
  const cachedGrant = fastRelative && !fastMedia ? null : peekCachedGrant(workspaceId, requested, file);
  const candidatePath = (fastRelative && !fastMedia)
    ? fastRelative
    : (cachedGrant?.value.target.kind === "file" ? cachedGrant.value.target.path : null);
  const candidateAbsolute = (fastRelative && !fastMedia)
    ? requested
    : (cachedGrant?.value.absolute ?? requested);
  if (!candidatePath) return null;
  const media = viewKindOf(candidatePath.toLowerCase());
  if (media === "document") {
    const fresh = Boolean(cachedGrant && now - cachedGrant.fetchedAt < FRESH_PREFETCH_MS);
    return {
      loaded: { state: "document", path: candidatePath },
      absolute: candidateAbsolute,
      gitDiff: null,
      textFresh: fresh,
      diffFresh: true,
    };
  }
  if (media) {
    const fresh = Boolean(cachedGrant && now - cachedGrant.fetchedAt < FRESH_PREFETCH_MS);
    return {
      loaded: { state: "media", kind: media, path: candidatePath },
      absolute: candidateAbsolute,
      gitDiff: null,
      textFresh: fresh,
      diffFresh: true,
    };
  }
  const cachedText = peekCachedTextFile(workspaceId, candidatePath);
  if (!cachedText) return null;
  const shouldLookupGitDiff = Boolean(
    (file.fromChat || file.lookupGitDiff) && (!file.diff?.length || file.preferGitDiff),
  );
  const cachedDiff = shouldLookupGitDiff ? peekCachedDiff(workspaceId, candidatePath, file) : null;
  return {
    loaded: loadedFromTextFile(candidatePath, cachedText.value),
    absolute: candidateAbsolute,
    gitDiff: cachedDiff?.value ?? null,
    textFresh: now - cachedText.fetchedAt < FRESH_PREFETCH_MS,
    diffFresh: !shouldLookupGitDiff || Boolean(cachedDiff && now - cachedDiff.fetchedAt < FRESH_PREFETCH_MS),
  };
}

/**
 * The side panel's File tab: opens the clicked file directly in a long-lived
 * Monaco editor with inline red/green diff overlays, synchronous syntax
 * coloring on frame 0, hover-prefetch SWR cache, and non-blocking git diff
 * streaming so files appear immediately instead of waiting on git.
 */
export function FileTab() {
  // Keep this component type stable once mounted, including across tab changes.
  const [FileEditor] = useState(() => preparedFileEditor ?? LazyFileEditor);
  const t = useT();
  const file = useSideFileStore((state) => state.file);
  const nonce = useSideFileStore((state) => state.nonce);
  // One choice of workspace for the tab and every prefetch, so they share a cache.
  const { id: workspaceId, path: workspacePath } = useSideFileWorkspace();
  const [manualView, setManualView] = useState<{ nonce: number; view: SideFileView } | null>(null);
  const [editTarget, setEditTarget] = useState<{ nonce: number; line: number; focusSeq: number } | null>(null);
  const [reloadRequest, setReloadRequest] = useState<{ nonce: number; workspaceId: string | null; count: number } | null>(null);
  const reload = reloadRequest?.nonce === nonce && reloadRequest.workspaceId === workspaceId
    ? reloadRequest.count : 0;
  const bodyRef = useRef<HTMLDivElement | null>(null);
  const scrolledKeyRef = useRef<string | null>(null);
  const [draftState, setDraftState] = useState<{ key: string; text: string } | null>(null);
  const splitHostRef = useRef<HTMLDivElement>(null);
  const [splitWide, setSplitWide] = useState(false);

  const requested = file ? absoluteFilePath(file.path, file.folder) : "";
  const [saveCount, setSaveCount] = useState(0);
  const loadKey = JSON.stringify([nonce, workspaceId, reload, saveCount]);
  const syncCached = useMemo(
    () => peekCachedSideResult(workspaceId, workspacePath, file, requested, reload),
    [workspaceId, workspacePath, file, requested, reload, saveCount],
  );
  const [result, setResult] = useState<{ key: string; loaded: Loaded; absolute: string; gitDiff: FileDiff | null } | null>(null);
  const activeResult = result?.key === loadKey ? result : null;
  const loaded: Loaded = activeResult ? activeResult.loaded : (syncCached ? syncCached.loaded : { state: "loading" });
  const absolute = activeResult ? activeResult.absolute : (syncCached ? syncCached.absolute : requested);
  const gitDiff = activeResult ? activeResult.gitDiff : (syncCached ? syncCached.gitDiff : null);

  // Keep the last ready text file snapshot so the long-lived Monaco editor never unmounts on switches.
  const lastReadyRef = useRef<{
    workspaceId: string;
    path: string;
    text: string;
    version: string;
    encoding: string;
    eol: LineEnding;
  } | null>(null);
  if (loaded.state === "ready" && workspaceId) {
    lastReadyRef.current = {
      workspaceId,
      path: loaded.path,
      text: loaded.text,
      version: loaded.version,
      encoding: loaded.encoding,
      eol: loaded.eol,
    };
  }

  useEffect(() => {
    if (!file || !requested) return;
    // Start loading the editor chunk in parallel with reading the file so it opens with no flash.
    void loadFileEditor();
    let cancelled = false;
    let latestDiff: FileDiff | null | undefined = undefined;
    const force = reload > 0;
    const finishText = (nextLoaded: Loaded, nextAbsolute = requested, initialDiff: FileDiff | null | undefined = undefined) => {
      if (cancelled) return;
      setResult((current) => ({
        key: loadKey,
        loaded: nextLoaded,
        absolute: nextAbsolute,
        gitDiff: initialDiff !== undefined
          ? initialDiff
          : latestDiff !== undefined
            ? latestDiff
            : current?.key === loadKey
              ? current.gitDiff
              : (syncCached?.gitDiff ?? null),
      }));
    };
    const finishDiff = (nextDiff: FileDiff | null) => {
      if (cancelled) return;
      latestDiff = nextDiff;
      setResult((current) => {
        if (current?.key === loadKey) {
          return current.gitDiff === nextDiff ? current : { ...current, gitDiff: nextDiff };
        }
        if (syncCached) {
          return { key: loadKey, loaded: syncCached.loaded, absolute: syncCached.absolute, gitDiff: nextDiff };
        }
        return { key: loadKey, loaded: { state: "loading" }, absolute: requested, gitDiff: nextDiff };
      });
    };

    if (!workspaceId) { finishText({ state: "no_workspace" }); return; }
    const shouldLookupGitDiff = Boolean(
      (file.fromChat || file.lookupGitDiff) && (!file.diff?.length || file.preferGitDiff),
    );
    // If hover-prefetch just loaded fresh text + diff within 1.5s, zero network requests are needed.
    if (!force && syncCached?.textFresh && syncCached.diffFresh) return;

    const loadGranted = async (granted: OpenedPath, resolvedAbsolute: string) => {
      if (cancelled) return;
      if (granted.kind === "directory") {
        finishText(file.fromChat ? { state: "directory", listing: granted } : { state: "unavailable" }, resolvedAbsolute, null);
        return;
      }
      const media = viewKindOf(granted.path.toLowerCase());
      if (media === "document") {
        finishText({ state: "document", path: granted.path }, resolvedAbsolute, null);
        return;
      }
      if (media) {
        finishText({ state: "media", kind: media, path: granted.path }, resolvedAbsolute, null);
        return;
      }
      // Let the visible text take the first free connection. A patch can arrive later.
      const reading = loadTextFileCached(workspaceId, granted.path, { force });
      const patch = shouldLookupGitDiff
        ? loadGitDiffCached(workspaceId, granted.path, resolvedAbsolute, file, { force }) : null;
      finishText(loadedFromTextFile(granted.path, await reading), resolvedAbsolute);
      if (patch) void patch.then(finishDiff);
    };

    void (async () => {
      // Fast-path: workspace text files skip the serial POST /outside-files roundtrip and read directly.
      // Media and Office documents always resolve through /outside-files first so existence is verified
      // and bare or relative names in subfolders, external worktrees, or archives never hit a 404 viewer.
      const fastRelative = !file.path.trim().endsWith("/") && !file.path.trim().endsWith("\\")
        ? workspaceRelativePath(requested, workspacePath)
        : null;
      const fastMedia = fastRelative ? viewKindOf(fastRelative.toLowerCase()) : null;
      if (fastRelative && !fastMedia) {
        const reading = loadTextFileCached(workspaceId, fastRelative, { force });
        // Start both reads immediately. Only publish the diff of the path
        // whose text actually opened, even if a failed candidate finishes late.
        const patch = shouldLookupGitDiff
          ? loadGitDiffCached(workspaceId, fastRelative, requested, file, { force }) : null;
        try {
          finishText(loadedFromTextFile(fastRelative, await reading), requested);
          if (patch) void patch.then(finishDiff);
          return;
        } catch {
          // Could be a directory, renamed/moved file, or deleted file: fall through to full resolution.
        }
      }
      try {
        const { target: granted, absolute: resolvedAbsolute } = await resolveGrantedPathCached(
          workspaceId,
          file,
          requested,
          { force },
        );
        await loadGranted(granted, resolvedAbsolute);
      } catch {
        // A deleted file cannot be read from disk, but git still holds its deletion diff.
        const deletedDiff = shouldLookupGitDiff
          ? await loadGitDiffCached(workspaceId, null, requested, file, { force })
          : null;
        finishText({ state: "unavailable" }, requested, deletedDiff);
      }
    })();
    return () => { cancelled = true; };
  }, [file, requested, workspaceId, workspacePath, loadKey, reload, syncCached]);

  // A save reached the disk: the tab's copy and SWR cache follow so flipping views reads what was saved.
  const saved = (done: SavedFile) => {
    if (workspaceId && loaded.state === "ready") {
      seedCachedTextFile(workspaceId, loaded.path, {
        workspace_id: workspaceId,
        path: loaded.path,
        text: done.text,
        version: done.version,
        size: done.text.length,
        encoding: done.encoding,
        eol: done.eol,
        binary: false,
        too_large: false,
      });
    } else {
      return; // A save finished while another file was still opening.
    }
    // Restart the read effect on the saved version. Its new key rejects old
    // responses and its fresh text is ready while the new diff is in flight.
    setReloadRequest(null);
    setSaveCount((count) => count + 1);
  };
  // Reading the disk again drops the unsaved text and forces a fresh disk + git read.
  const readAgain = () => {
    if (workspaceId && loaded.state === "ready") {
      discardDraft(workspaceId, loaded.path);
      invalidateFileCache(workspaceId, loaded.path, requested);
    } else if (workspaceId && requested) {
      invalidateFileCache(workspaceId, requested, requested);
    }
    setDraftState(null);
    setReloadRequest({ nonce, workspaceId, count: reload + 1 });
  };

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

  const hasToolDiff = Boolean(file?.diff?.length);
  const hasGitDiff = Boolean(gitDiff?.hunks.length);
  const useGitDiff = hasGitDiff && (Boolean(file?.preferGitDiff) || !hasToolDiff);
  const hasChange = hasToolDiff || hasGitDiff;
  const changes = useMemo(() => file?.diff ?? [], [file?.diff]);
  const sameFile = new Set(changes.map((change) => change.path.trim().replace(/\\/g, "/").toLowerCase())).size <= 1;
  // Open directly in the live Monaco editor (with inline red/green diff overlays) whenever the file
  // is readable; only fall back to the standalone Change view when the file is deleted/unreadable.
  const defaultView: "file" | "change" = hasChange && (loaded.state === "unavailable" || !sameFile) ? "change" : "file";
  // Markdown opens rendered, unless the click named a line or an edit.
  const isMarkdown = renderKindOf(absolute.toLowerCase()) === "markdown";
  const hasPreview = isMarkdown || (Boolean(file?.preview) && /\.html?$/i.test(absolute));
  const openingView: SideFileView = defaultView === "file" && hasPreview && !file?.line && !hasToolDiff ? "preview" : defaultView;
  const chosenView = manualView?.nonce === nonce ? manualView.view : openingView;
  const shown: SideFileView = (chosenView === "change" && hasChange) || (chosenView === "preview" && hasPreview)
    || (chosenView === "split" && isMarkdown) ? chosenView : "file";
  const readyText = loaded.state === "ready" ? loaded.text : null;
  const activeTarget = resolveActiveComposerTarget();
  const targetComments = useFileCommentsStore((state) => (activeTarget ? state.byTarget[activeTarget] ?? NO_FILE_COMMENTS : NO_FILE_COMMENTS));
  const displayPath = useMemo(() => {
    const cleanAbs = absolute.replace(/\\/g, "/");
    const root = (file?.folder ?? "").trim().replace(/\\/g, "/").replace(/\/+$/, "");
    if (root && isInsideFolderPath(cleanAbs, root)) return cleanAbs.slice(root.length + 1);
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
    () => (shown === "change" && useGitDiff && gitDiff
      ? (readyText !== null ? expandFullFileHunks(gitDiff.hunks, readyText) : gitDiff.hunks)
      : null),
    [shown, useGitDiff, gitDiff, readyText],
  );
  const toolEdits = useMemo(
    () => (!useGitDiff && sameFile && readyText !== null && changes.length
      ? fileEditHunks(changes, readyText)
      : null),
    [useGitDiff, sameFile, readyText, changes],
  );
  const toolRawHunks = useMemo(() => toolEdits?.flat() ?? null, [toolEdits]);
  const toolFullHunks = useMemo(
    () => (shown === "change" && toolRawHunks && readyText !== null ? expandFullFileHunks(toolRawHunks, readyText) : null),
    [shown, toolRawHunks, readyText],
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

  // Split lies side by side only when the panel is wide enough.
  useEffect(() => {
    const node = splitHostRef.current;
    if (shown !== "split" || !node || typeof ResizeObserver === "undefined") return;
    const measure = () => setSplitWide(node.clientWidth >= SPLIT_HORIZONTAL_MIN_PX);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, [shown, loaded.state]);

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
  const liveMarkdownText = loaded.state === "ready"
    ? (draftState?.key === loadKey
      ? draftState.text
      : (workspaceId ? getDraft(workspaceId, loaded.path)?.text : undefined) ?? loaded.text)
    : "";
  const sideSyncKey = loaded.state === "ready" && workspaceId ? `side:${workspaceId}\u0000${loaded.path}` : undefined;
  const jumpToLine = (line: number) => setEditTarget((prev) => ({ nonce, line, focusSeq: (prev?.focusSeq ?? 0) + 1 }));
  const added = useGitDiff ? (gitDiff?.added ?? 0) : hasToolDiff ? changes.reduce((sum, change) => sum + change.added, 0) : 0;
  const removed = useGitDiff ? (gitDiff?.removed ?? 0) : hasToolDiff ? changes.reduce((sum, change) => sum + change.removed, 0) : 0;
  const setView = (next: SideFileView) => setManualView({ nonce, view: next });
  const tabButton = (id: SideFileView, label: string) => <button type="button" role="tab" aria-selected={shown === id}
    onClick={() => setView(id)}
    className={cn("rounded-md px-2 py-0.5 text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
      shown === id ? "bg-secondary text-foreground" : "text-muted-foreground hover:text-foreground")}>{label}</button>;

  const showLiveEditor = (shown === "file" || shown === "split") && loaded.state === "ready" && Boolean(workspaceId);
  const persistentEditor = lastReadyRef.current;

  return <section
    data-testid="side-file-tab"
    aria-label={t("ide_side_panel.tabs.file")}
    className="flex h-full min-h-0 flex-col"
    onKeyDown={(event) => {
      if (!isMarkdown || event.altKey || !(event.ctrlKey || event.metaKey) || !event.shiftKey) return;
      if (event.key.toLowerCase() !== "v") return;
      event.preventDefault();
      event.stopPropagation();
      setView(shown === "preview" ? "file" : "preview");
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
        {(activeEditTarget?.line ?? file.line) && (shown === "file" || shown === "split") && <span className="ml-1.5 shrink-0 text-muted-foreground" data-testid="side-file-line">L{activeEditTarget?.line ?? file.line}</span>}
      </span>
      {hasChange && <DiffStat added={added} removed={removed} />}
      {(hasChange || hasPreview) && <div role="tablist" aria-label={t("ide_side_panel.file.views")} className="flex shrink-0 items-center gap-0.5">
        {hasPreview && tabButton("preview", t("ide_side_panel.file.view_preview"))}
        {isMarkdown && tabButton("split", t("ide_side_panel.file.view_split"))}
        {tabButton("file", t(hasPreview ? "ide_side_panel.file.view_source" : "ide_side_panel.file.view_file"))}
        {hasChange && tabButton("change", t("ide_side_panel.file.view_change"))}
      </div>}
      <button type="button" aria-label={t("ide_side_panel.file.reload")} title={t("ide_side_panel.file.reload")}
        onClick={readAgain}
        className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
        <RefreshCw aria-hidden className="h-3.5 w-3.5" />
      </button>
    </header>
    <div ref={bodyRef} className="relative min-h-0 flex-1 overflow-auto scrollbar-jarvis" data-testid="side-file-body" data-view={shown}>
      {/* Keep the long-lived Monaco editor mounted once any text file has loaded so
          switching files or flipping File/Change swaps models in ~0.2 ms with zero teardown. */}
      {persistentEditor && (
        <div ref={splitHostRef} data-testid={shown === "split" ? "side-file-split" : undefined}
          className={cn("h-full w-full", shown === "split" && cn("flex min-h-0", splitWide ? "flex-row" : "flex-col"), !showLiveEditor && "hidden")}>
          <div className={shown === "split" ? cn("min-h-0 min-w-0 flex-1", splitWide ? "border-r border-border" : "border-b border-border") : "h-full w-full"}>
          <Suspense fallback={
            <QuickFileView path={persistentEditor.path} text={persistentEditor.text} hunks={showLiveEditor ? editorDiffHunks : null}
              line={activeEditTarget?.line ?? file.line} label={t("ide_side_panel.file.loading")} />
          }>
            <FileEditor
              workspaceId={persistentEditor.workspaceId}
              path={persistentEditor.path}
              text={persistentEditor.text}
              version={persistentEditor.version}
              encoding={persistentEditor.encoding}
              eol={persistentEditor.eol}
              line={activeEditTarget?.line ?? file.line}
              focusSeq={activeEditTarget?.focusSeq}
              diffHunks={showLiveEditor ? editorDiffHunks : null}
              syncFileKey={shown === "split" ? sideSyncKey : undefined}
              onChange={isMarkdown ? handleEditorChange : undefined}
              onSaved={saved}
              onReload={readAgain}
              review={reviewConfig ? { displayPath, onAddComment: reviewConfig.onAddComment } : undefined}
            />
          </Suspense>
          </div>
          {shown === "split" && <div className="min-h-0 min-w-0 flex-1">
            <MarkdownDocument
              text={liveMarkdownText}
              compact
              testId="side-file-markdown"
              syncFileKey={sideSyncKey}
              resolveImageUrl={resolveMarkdownImage}
              onOpenLink={handleOpenMarkdownLink}
              onJumpToLine={jumpToLine}
            />
          </div>}
        </div>
      )}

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
                  hunks={toolEdits?.[index] ?? editHunks(change, null)}
                  review={sameFile ? reviewConfig : buildReviewConfig(absoluteFilePath(change.path, file.folder), change.path)}
                  onEditLine={sameFile ? handleEditLine : undefined}
                />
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
              onJumpToLine={(targetLine) => { jumpToLine(targetLine); setView("file"); }}
            />
            : <HtmlStaticPreview name={name} text={loaded.text} />)
        : showLiveEditor
          ? null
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
                      <button type="button"
                        onPointerEnter={() => {
                          if (!entry.is_directory) {
                            prefetchSideFile(workspaceId, workspacePath, {
                              path: absoluteFilePath(entry.path, absolute),
                              folder: "",
                              diff: null,
                              fromChat: true,
                            });
                          }
                        }}
                        onClick={() => useSideFileStore.getState().show({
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
              ? <MediaViewer kind={loaded.kind} workspaceId={workspaceId} path={loaded.path} reloadKey={reload} onOpenExternally={() => void openLocalPath(absolute)} />
            : loaded.state === "document" && workspaceId
              ? <ExtractedPreview workspaceId={workspaceId} path={loaded.path} note={t("code_editor.document_note")} onOpenExternally={() => void openLocalPath(absolute)} />
              : <Notice message={loaded.state === "unavailable" && named
                // A bare name was looked for in the thread's folder and the home folder, and is in neither.
                ? fill(t("ide_side_panel.file.not_found"), { file: name, folder: file.folder.replace(/[\\/]+$/, "").split(/[\\/]/).pop() ?? "" })
                : t(`ide_side_panel.file.${loaded.state === "media" || loaded.state === "document" ? "unavailable" : loaded.state}`)}>
                {/* A file this panel cannot show (a program, an archive, one past the size cap) opens on the computer. */}
                {(loaded.state === "binary" || loaded.state === "too_large") && <OpenExternallyButton onClick={() => void openLocalPath(absolute)} />}
                {hasChange && <button type="button" onClick={() => setView("change")}
                  className="rounded-md border border-border px-3 py-1 text-sm text-foreground hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                  {t("ide_side_panel.file.show_change")}
                </button>}
              </Notice>}
    </div>
  </section>;
}
