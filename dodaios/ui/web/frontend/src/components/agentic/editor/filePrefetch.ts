import {
  fetchHeadText,
  loadTextFile,
  openOutsideFile,
  type OpenedPath,
  type TextFile,
} from "./editorApi";
import { viewKindOf } from "./fileKinds";
import { prepareGrammar, prepareSyntaxEngine, warmScanners } from "./syntaxAssets";
import { previewLanguage } from "./fileLanguage";
import {
  fetchFileDiff,
  fetchFolderFileDiff,
  type FileDiff,
} from "@/components/agentic/sidePanel/explorer/explorerApi";
import { resolveChatPath } from "@/components/agentic/threads/openPathBeside";
import { absoluteFilePath, type SideFile } from "@/store/sideFile";

/** Max entries per LRU cache so memory stays bounded across long sessions. */
const MAX_CACHE_ENTRIES = 64;

/**
 * If a hover-prefetch finished within this window, an immediate click reuses
 * the result without firing a redundant back-to-back request. Older hits still
 * render synchronously on frame 0 and quietly revalidate in the background.
 */
export const FRESH_PREFETCH_MS = 1500;

interface CacheEntry<T> {
  value: T;
  fetchedAt: number;
}

const textCache = new Map<string, CacheEntry<TextFile>>();
const inFlightText = new Map<string, Promise<TextFile>>();

const grantCache = new Map<string, CacheEntry<{ target: OpenedPath; absolute: string }>>();
const inFlightGrant = new Map<string, Promise<{ target: OpenedPath; absolute: string }>>();

const diffCache = new Map<string, CacheEntry<FileDiff | null>>();
const inFlightDiff = new Map<string, Promise<FileDiff | null>>();

const headTextCache = new Map<string, CacheEntry<string | null>>();
const inFlightHeadText = new Map<string, Promise<string | null>>();

function lruSet<T>(map: Map<string, T>, key: string, value: T): void {
  if (map.has(key)) map.delete(key);
  map.set(key, value);
  while (map.size > MAX_CACHE_ENTRIES) {
    const oldest = map.keys().next().value;
    if (oldest === undefined) break;
    map.delete(oldest);
  }
}

function normalizePath(path: string): string {
  return path.trim().replace(/\\/g, "/").replace(/\/+$/, "");
}

function isAbsolutePath(path: string): boolean {
  return /^(?:[a-z]:[\\/]|[\\/]|~(?:[\\/]|$))/i.test(path.trim());
}

/** True when `absolute` sits inside `folder` (case-insensitive on Windows drive paths). */
export function isInsideFolderPath(absolute: string, folder: string): boolean {
  const clean = normalizePath(absolute);
  const root = normalizePath(folder);
  if (!clean || !root) return false;
  const fold = /^[a-z]:\//i.test(clean) || /^[a-z]:\//i.test(root);
  return (fold ? clean.toLowerCase() : clean).startsWith(`${fold ? root.toLowerCase() : root}/`);
}

/**
 * Compute the workspace-relative POSIX path for `absolute` when it lies inside
 * `workspacePath`, or null otherwise. Lets callers read workspace files in 1
 * roundtrip directly via `/text-file` instead of serializing `/outside-files`.
 */
export function workspaceRelativePath(absolute: string, workspacePath: string | null | undefined): string | null {
  if (!workspacePath) return null;
  const clean = normalizePath(absolute);
  const root = normalizePath(workspacePath);
  if (!clean || !root || !isInsideFolderPath(clean, root)) return null;
  const relative = clean.slice(root.length + 1);
  if (!relative || relative.split("/").some((segment) => segment === "..")) return null;
  return relative;
}

const textKey = (workspaceId: string, path: string) => `${workspaceId}\0${path.replace(/\\/g, "/")}`;
type GrantContext = Pick<SideFile, "folders" | "candidates" | "extraFolders">;
const grantPrefix = (workspaceId: string, requested: string) => `${workspaceId}\0${normalizePath(requested)}\0`;
const grantKey = (workspaceId: string, requested: string, context?: GrantContext) => {
  const scope = [
    ...(context?.folders ?? []).map(normalizePath),
    "\x01",
    ...(context?.candidates ?? []).map(normalizePath),
    "\x01",
    ...(context?.extraFolders ?? []).map(normalizePath),
  ].join("\x02");
  return `${grantPrefix(workspaceId, requested)}${scope}`;
};
const headKey = (workspaceId: string, path: string, ref = "") => `${workspaceId}\0${path.replace(/\\/g, "/")}\0${ref}`;

export function diffCacheKey(
  workspaceId: string,
  pathOrAbsolute: string,
  file: Pick<SideFile, "commits" | "sinceMs">,
): string {
  return `${workspaceId}\0${normalizePath(pathOrAbsolute)}\0${(file.commits ?? []).join(",")}\0${file.sinceMs ?? ""}`;
}

export function peekCachedTextFile(workspaceId: string, path: string): CacheEntry<TextFile> | null {
  const entry = textCache.get(textKey(workspaceId, path));
  return entry ?? null;
}

/** Observe the read started by the open action. Never initiate a second read for a preview. */
export function openingText(workspaceId: string, path: string): Promise<TextFile> | undefined {
  const key = textKey(workspaceId, path);
  const pending = inFlightText.get(key);
  if (pending) return pending;
  const cached = textCache.get(key);
  if (cached && Date.now() - cached.fetchedAt < FRESH_PREFETCH_MS) return Promise.resolve(cached.value);
}

export function seedCachedTextFile(workspaceId: string, path: string, file: TextFile): void {
  const key = textKey(workspaceId, path);
  inFlightText.delete(key);
  lruSet(textCache, key, { value: file, fetchedAt: Date.now() });
  invalidateDiff(workspaceId, path);
}

function invalidateDiff(workspaceId: string, path: string, requested?: string): void {
  // A save invalidates all comparison contexts for this exact file only.
  const paths = [normalizePath(path).toLowerCase()];
  if (requested) paths.push(normalizePath(requested).toLowerCase());
  for (const key of [...diffCache.keys(), ...inFlightDiff.keys()]) {
    const [workspace, candidate] = key.split("\0", 2);
    if (workspace !== workspaceId || !paths.includes(candidate.toLowerCase())) continue;
    diffCache.delete(key);
    inFlightDiff.delete(key);
  }
}

export function loadTextFileCached(
  workspaceId: string,
  path: string,
  { force = false }: { force?: boolean } = {},
): Promise<TextFile> {
  const key = textKey(workspaceId, path);
  if (!force) {
    const cached = textCache.get(key);
    if (cached && Date.now() - cached.fetchedAt < FRESH_PREFETCH_MS) {
      return Promise.resolve(cached.value);
    }
    const existing = inFlightText.get(key);
    if (existing) return existing;
  }
  const req = loadTextFile(workspaceId, path)
    .then((file) => {
      // A save, invalidation or explicit reload may have passed this read.
      if (inFlightText.get(key) === req) lruSet(textCache, key, { value: file, fetchedAt: Date.now() });
      return file;
    })
    .finally(() => {
      if (inFlightText.get(key) === req) inFlightText.delete(key);
    });
  inFlightText.set(key, req);
  return req;
}

export function peekCachedGrant(
  workspaceId: string,
  requested: string,
  context?: GrantContext,
): CacheEntry<{ target: OpenedPath; absolute: string }> | null {
  return grantCache.get(grantKey(workspaceId, requested, context)) ?? null;
}

export function resolveGrantedPathCached(
  workspaceId: string,
  file: Pick<SideFile, "path" | "folder" | "folders" | "candidates" | "extraFolders" | "fromChat">,
  requested: string,
  { force = false }: { force?: boolean } = {},
): Promise<{ target: OpenedPath; absolute: string }> {
  const key = grantKey(workspaceId, requested, file);
  if (!force) {
    const cached = grantCache.get(key);
    if (cached) return Promise.resolve(cached.value);
    const existing = inFlightGrant.get(key);
    if (existing) return existing;
  }
  const req = (async () => {
    if (file.fromChat) {
      return resolveChatPath(
        workspaceId,
        file.path,
        file.folder,
        file.folders,
        file.candidates,
        file.extraFolders,
      );
    }
    try {
      return { target: await openOutsideFile(workspaceId, requested), absolute: requested };
    } catch (error) {
      if (!file.candidates?.length && !file.extraFolders?.length) throw error;
      return resolveChatPath(
        workspaceId,
        file.path,
        file.folder,
        file.folders,
        file.candidates,
        file.extraFolders,
      );
    }
  })().then((resolved) => {
    if (inFlightGrant.get(key) === req) lruSet(grantCache, key, { value: resolved, fetchedAt: Date.now() });
    return resolved;
  }).finally(() => {
    if (inFlightGrant.get(key) === req) inFlightGrant.delete(key);
  });
  inFlightGrant.set(key, req);
  return req;
}

export function peekCachedDiff(
  workspaceId: string,
  pathOrAbsolute: string,
  file: Pick<SideFile, "commits" | "sinceMs">,
): CacheEntry<FileDiff | null> | null {
  return diffCache.get(diffCacheKey(workspaceId, pathOrAbsolute, file)) ?? null;
}

export function loadGitDiffCached(
  workspaceId: string,
  grantedPath: string | null,
  absolute: string,
  file: Pick<SideFile, "folder" | "folders" | "commits" | "sinceMs">,
  { force = false }: { force?: boolean } = {},
): Promise<FileDiff | null> {
  const key = diffCacheKey(workspaceId, grantedPath || absolute, file);
  if (!force) {
    const cached = diffCache.get(key);
    if (cached && Date.now() - cached.fetchedAt < FRESH_PREFETCH_MS) {
      return Promise.resolve(cached.value);
    }
    const existing = inFlightDiff.get(key);
    if (existing) return existing;
  }
  const options = { commits: file.commits, sinceMs: file.sinceMs };
  const matchingFolder = [file.folder, ...(file.folders ?? [])].find((root) => root && isInsideFolderPath(absolute, root));
  const req = (async () => {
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
      return undefined; // A failed diff stays retryable, unlike a confirmed empty diff.
    }
  })().then((value) => {
    if (inFlightDiff.get(key) === req && value !== undefined) lruSet(diffCache, key, { value, fetchedAt: Date.now() });
    return value ?? null;
  }).finally(() => {
    if (inFlightDiff.get(key) === req) inFlightDiff.delete(key);
  });
  inFlightDiff.set(key, req);
  return req;
}

export function peekCachedHeadText(workspaceId: string, path: string, ref = ""): CacheEntry<string | null> | null {
  return headTextCache.get(headKey(workspaceId, path, ref)) ?? null;
}

export function fetchHeadTextCached(
  workspaceId: string,
  path: string,
  ref = "",
  { force = false }: { force?: boolean } = {},
): Promise<string | null> {
  const key = headKey(workspaceId, path, ref);
  if (!force) {
    const cached = headTextCache.get(key);
    if (cached && Date.now() - cached.fetchedAt < FRESH_PREFETCH_MS) {
      return Promise.resolve(cached.value);
    }
    const existing = inFlightHeadText.get(key);
    if (existing) return existing;
  }
  const req = fetchHeadText(workspaceId, path, ref)
    .then((text) => {
      if (inFlightHeadText.get(key) === req) lruSet(headTextCache, key, { value: text, fetchedAt: Date.now() });
      return text;
    })
    .finally(() => {
      if (inFlightHeadText.get(key) === req) inFlightHeadText.delete(key);
    });
  inFlightHeadText.set(key, req);
  return req;
}

export function invalidateFileCache(workspaceId: string, path: string, requested?: string): void {
  textCache.delete(textKey(workspaceId, path));
  inFlightText.delete(textKey(workspaceId, path));
  if (requested) {
    const prefix = grantPrefix(workspaceId, requested);
    for (const key of [...grantCache.keys()]) if (key.startsWith(prefix)) grantCache.delete(key);
    for (const key of [...inFlightGrant.keys()]) if (key.startsWith(prefix)) inFlightGrant.delete(key);
  }
  headTextCache.delete(headKey(workspaceId, path));
  inFlightHeadText.delete(headKey(workspaceId, path));
  invalidateDiff(workspaceId, path, requested);
}

export function clearFilePrefetchCaches(): void {
  textCache.clear();
  inFlightText.clear();
  grantCache.clear();
  inFlightGrant.clear();
  diffCache.clear();
  inFlightDiff.clear();
  headTextCache.clear();
  inFlightHeadText.clear();
}

// ---- Lazy chunk warmers (strictly off the boot critical path) ----------------

let firstGrammarRequested = false;
let sideEditorWarmed = false;
let codeEditorWarmed = false;

const isTestEnv = typeof import.meta !== "undefined" && import.meta.env?.MODE === "test";

/** Start the requested grammar alongside the text and editor downloads. */
export function warmSyntax(path: string, first = false): void {
  const id = previewLanguage(path);
  if (!id || id === "plaintext") return;
  if (first && firstGrammarRequested) return;
  if (first) firstGrammarRequested = true;
  void prepareGrammar(id)
    .then((grammar) => {
      // TextMate compiles its first scanner on first use. Only speculate on
      // the first referenced language, without reading any file on disk.
      if (first && grammar) window.requestIdleCallback?.(() => grammar.tokenizeLine2("", null));
    })
    .catch((error: unknown) => console.warn("Could not preload editor syntax", error));
}

// React.lazy suspends for a microtask even for an already evaluated module.
// Reuse a completed import so a warm open never builds a throwaway preview.
export let preparedFileEditor: typeof import("../sidePanel/file/FileEditor").default | undefined;
export async function loadFileEditor() {
  const module = await import("../sidePanel/file/FileEditor");
  preparedFileEditor = module.default;
  return module;
}

/** Evaluate the editor on a file interaction, after its background fetch. */
export function warmSideFileEditor(): void {
  if (sideEditorWarmed || isTestEnv) return;
  sideEditorWarmed = true;
  void import("./monacoRuntime").catch(() => { sideEditorWarmed = false; /* best-effort preload; retry on next open */ });
  void import("../sidePanel/file/FileTab").catch(() => { /* best-effort chunk preload */ });
  void loadFileEditor().catch(() => { /* best-effort chunk preload */ });
}

/** Preload CodeEditorStage + EditorSurface + Monaco runtime so Folder/Changes clicks are instant. */
export function warmCodeEditor(): void {
  if (codeEditorWarmed || isTestEnv) return;
  codeEditorWarmed = true;
  void import("./monacoRuntime").catch(() => { codeEditorWarmed = false; /* best-effort preload; retry on next open */ });
  void import("./CodeEditorStage").catch(() => { /* best-effort chunk preload */ });
  void import("./EditorSurface").catch(() => { /* best-effort chunk preload */ });
}

/**
 * A dynamic import executes editor setup on the main thread, even if the
 * import was initiated during idle time. Prepare only the module graph here.
 * File intent and explicit opens still import the actual editor normally.
 */
export function scheduleIdeEditorWarmup(): () => void {
  if (typeof document === "undefined") return () => {};
  const hint = document.head.querySelector<HTMLMetaElement>('meta[name="ide-editor-modules"]');
  if (!hint || hint.dataset.prepared) return () => {};
  let idleId: number | undefined;
  const run = () => {
    if (hint.dataset.prepared || document.hidden) return;
    hint.dataset.prepared = "true";
    for (const url of hint.content.split(" ")) {
      if (!/^\/assets\/[\w-]+\.js$/.test(url)) continue;
      const link = document.createElement("link");
      link.rel = "modulepreload";
      link.crossOrigin = "anonymous";
      link.setAttribute("fetchpriority", "low");
      link.href = url;
      document.head.appendChild(link);
    }
  };
  const timer = window.setTimeout(() => {
    if (window.requestIdleCallback) idleId = window.requestIdleCallback(run);
    else run();
  }, 1200);
  return () => {
    window.clearTimeout(timer);
    if (idleId !== undefined) window.cancelIdleCallback?.(idleId);
  };
}

// Hovering across a list must not fill the connection pool ahead of a click.
// Drop surplus guesses rather than queueing work for rows already passed.
const MAX_SPECULATIVE_READS = 2;
let speculativeReads = 0;
export function tryFilePrefetch(read: () => Promise<unknown>): void {
  if (speculativeReads >= MAX_SPECULATIVE_READS) return;
  ++speculativeReads;
  void read().catch(() => { /* An explicit open retries and reports any error. */ })
    .finally(() => { --speculativeReads; });
}

/** Start the selected file and its actual comparison in parallel, even during hover traffic. */
export function startEditorReads(workspaceId: string, path: string, base?: { ref: string; path?: string }): void {
  // A warm model checks the version instead of requesting the whole file again.
  if (!peekCachedTextFile(workspaceId, path)) {
    void loadTextFileCached(workspaceId, path).catch(() => { /* The editor handles read failures. */ });
  }
  if (base?.path) {
    void loadTextFileCached(workspaceId, base.path).catch(() => { /* The diff view retries on demand. */ });
  } else if (!isAbsolutePath(path)) {
    // The edit view uses HEAD for its gutter. A diff tab may use the index or another commit.
    void fetchHeadTextCached(workspaceId, path, base?.ref).catch(() => { /* The editor can work without markers. */ });
  }
}

/**
 * A visible file tree is an explicit editing context. Use the first quiet
 * interval to initialize its editor, and cancel the job if the panel closes.
 * Rapid chat switches, wheel gestures and typing keep the interval moving.
 */
export function scheduleExplorerWarmup(
  prepare = warmCodeEditor,
  warmed: () => boolean = () => codeEditorWarmed,
): () => void {
  if (warmed() || typeof window === "undefined") return () => {};
  if (prepare === warmCodeEditor && !isTestEnv) {
    const { engine, languages } = prepareSyntaxEngine();
    void Promise.allSettled([engine, languages]);
  }
  const signals = ["pointerdown", "click", "keydown", "wheel", "input"] as const;
  let timer: number | undefined;
  let idle: number | undefined;
  const cancel = () => {
    window.clearTimeout(timer);
    if (idle !== undefined) window.cancelIdleCallback?.(idle);
    idle = undefined;
  };
  const dispose = () => {
    cancel();
    for (const signal of signals) window.removeEventListener(signal, arm, true);
    document.removeEventListener("visibilitychange", arm);
  };
  const run = () => {
    if (document.hidden) return;
    dispose();
    prepare();
  };
  function arm() {
    cancel();
    if (document.hidden) return;
    timer = window.setTimeout(() => {
      if (window.requestIdleCallback) idle = window.requestIdleCallback(run);
      else run();
    }, 500);
  }
  for (const signal of signals) window.addEventListener(signal, arm, { capture: true, passive: true });
  document.addEventListener("visibilitychange", arm);
  arm();
  return dispose;
}

/**
 * A thread that names files is a reading context: its first file click opens
 * the side editor. Prepare that editor in the first quiet interval, as the
 * file tree does, so even the first click after a start shows the editor at once.
 */
export function scheduleSideFileWarmup(firstPath?: string): () => void {
  if (firstPath && !isTestEnv) warmSyntax(firstPath, true);
  return scheduleExplorerWarmup(warmSideFileEditor, () => sideEditorWarmed || isTestEnv);
}

let hoverSequence = 0;

/** Hover-prefetch a workspace file (Explorer Folder / Changes) into RAM before the click lands. */
export function prefetchWorkspaceFile(
  workspaceId: string | null | undefined,
  path: string,
  { withHead = false, opening = false, base, row }: {
    withHead?: boolean; opening?: boolean; base?: { ref: string; path?: string }; row?: HTMLElement;
  } = {},
): void {
  if (!workspaceId || !path || isTestEnv) return;
  const sequence = ++hoverSequence;
  warmSyntax(path);
  warmCodeEditor();
  if (viewKindOf(path)) return;
  if (opening) return startEditorReads(workspaceId, path, base);
  tryFilePrefetch(async () => {
    const { text } = await loadTextFileCached(workspaceId, path);
    const language = previewLanguage(path);
    if (!text || !row || !language || language === "plaintext") return;
    const active = () => sequence === hoverSequence && row.matches(":hover");
    if (!active()) return;
    void prepareGrammar(language).then((grammar) => {
      if (grammar && active()) warmScanners(grammar, text, active);
    });
  });
  if (withHead) tryFilePrefetch(() => fetchHeadTextCached(workspaceId, path));
}

/** A read the person asked for by pressing: never dropped by the hover limit. */
function startFileRead(read: () => Promise<unknown>): void {
  void read().catch(() => { /* The File tab repeats the read and reports any error. */ });
}

/**
 * Prefetch a file referenced in chat so opening it in the side File tab is
 * instant. A hover is a guess and yields to the hover limit; `opening` (a
 * press) always starts its reads. Reads already cached or in flight are reused.
 */
export function prefetchSideFile(
  workspaceId: string | null | undefined,
  workspacePath: string | null | undefined,
  file: Pick<SideFile, "path" | "folder" | "folders" | "candidates" | "extraFolders" | "fromChat" | "diff" | "commits" | "sinceMs" | "lookupGitDiff" | "preferGitDiff">,
  { opening = false }: { opening?: boolean } = {},
): void {
  if (!workspaceId || !file.path || isTestEnv) return;
  warmSyntax(file.path);
  warmSideFileEditor();
  const requested = absoluteFilePath(file.path, file.folder);
  if (!requested || /[\\/]$/.test(file.path.trim())) return;
  const requestedMedia = viewKindOf(requested.toLowerCase());
  const shouldLookupGitDiff = Boolean(
    !requestedMedia && (file.fromChat || file.lookupGitDiff) && (!file.diff?.length || file.preferGitDiff),
  );
  const run = opening ? startFileRead : tryFilePrefetch;
  const fresh = (entry: { fetchedAt: number } | null) => Boolean(entry && Date.now() - entry.fetchedAt < FRESH_PREFETCH_MS);
  const fastRelative = !requestedMedia ? workspaceRelativePath(requested, workspacePath) : null;
  if (fastRelative) {
    if (!fresh(peekCachedTextFile(workspaceId, fastRelative))) run(() => loadTextFileCached(workspaceId, fastRelative));
    if (shouldLookupGitDiff && !fresh(peekCachedDiff(workspaceId, fastRelative, file))) {
      run(() => loadGitDiffCached(workspaceId, fastRelative, requested, file));
    }
    return;
  }
  run(async () => {
    const { target, absolute } = await resolveGrantedPathCached(workspaceId, file, requested);
    if (target.kind !== "file") return;
    if (viewKindOf(target.path.toLowerCase())) return;
    if (shouldLookupGitDiff && !fresh(peekCachedDiff(workspaceId, target.path, file))) {
      // The diff may take longer than the text; it must not hold the text back.
      (opening ? startFileRead : tryFilePrefetch)(() => loadGitDiffCached(workspaceId, target.path, absolute, file));
    }
    if (!fresh(peekCachedTextFile(workspaceId, target.path))) await loadTextFileCached(workspaceId, target.path);
  });
}
