/**
 * Concrete file paths and directories observed across a coding thread.
 *
 * Coding agents often inspect or edit a file by its full path in one step
 * (for example an external archive video or a file in a sibling git worktree),
 * then refer to it by its bare filename (`Dodaios-Desktop-Demo.mp4`) or a
 * shortened path (`check_readme_absolute_urls.py`, `assets/demo/hero.webp`) in
 * later reasoning traces or messages.
 *
 * Collecting observed paths across every runner's tool inputs, command strings,
 * tool outputs, reasoning blocks, assistant prose, user messages and nested
 * sub-agents lets a click resolve that reference to the real file on disk
 * without guessing blindly or rescanning the thread on every render.
 */
import { localPathFromChatHref, nativePathFromMarkdownUrl } from "@/components/agentchat/chatLinks";
import { isAbsoluteChatPath, splitLocation } from "@/components/agentchat/chatPaths";
import { fileRefKey, fileRefsInMarkdown, namedFolders } from "@/components/agentchat/fileRefs";
import type { TimelineItem, TurnBlock, TurnItem } from "@/components/agentchat/reduce";
import { absoluteFilePath } from "@/store/sideFile";

const MAX_CANDIDATES = 6;
const MAX_EXTRA_FOLDERS = 8;
/** Cap scanned bytes per tool output so huge logs never stall a click. */
const OUTPUT_HEAD_CHARS = 32_768;
const OUTPUT_TAIL_CHARS = 16_384;

/** Tool input keys that carry a single file or directory path across all runners. */
const DIRECT_PATH_KEYS = [
  "file_path", "path", "notebook_path", "filename", "file", "filePath",
  "TargetFile", "Path", "target_file", "AbsolutePath", "absolute_path",
  "source", "destination", "target",
] as const;

/** Tool input keys that explicitly name a directory or working folder. */
const FOLDER_PATH_KEYS = [
  "SearchPath", "SearchDirectory", "DirectoryPath", "target_directory",
  "directory", "dir", "cwd", "workdir", "working_directory", "root",
] as const;

/** Tool input keys that carry shell commands or scripts referencing paths. */
const COMMAND_KEYS = ["command", "CommandLine", "cmd", "script", "commands"] as const;

const QUOTED_WINDOWS_PATH = /(["'])([A-Za-z]:[\\/][^"'\r\n<>|*?\u0000-\u001f]+)\1/g;
const UNQUOTED_WINDOWS_PATH = /(?:^|[\s(=`[{,;])([A-Za-z]:[\\/][^\s"'`<>|*?()\[\]{},;]+)/g;
const LINE_WINDOWS_PATH = /^([A-Za-z]:[\\/][^<>|*?\r\n\u0000-\u001f]+?)(?:\s{2,}.*$|$)/gm;
const QUOTED_UNIX_PATH = /(["'])(\/(?:home|users|tmp|var|etc|opt|usr|mnt|media|srv|root|private|volumes|workspace|workspaces|data|app|code|src)\/[^"'\r\n\u0000-\u001f]+)\1/gi;
const UNQUOTED_UNIX_PATH = /(?:^|[\s(=`[{,;])(\/(?:home|users|tmp|var|etc|opt|usr|mnt|media|srv|root|private|volumes|workspace|workspaces|data|app|code|src)\/[^\s"'`<>|*?()\[\]{},;]+)/gi;
const HOME_PATH = /(?:^|[\s(=`[{,;])(~[\\/][^\s"'`<>|*?()\[\]{},;]+)/g;
const FILE_URI = /file:\/\/\/[^\s"'`<>|*?()\[\]{},;]+/gi;
const LINK_TARGET = /\]\((?:<([^>\n]+)>|([^)\s]+))\)/g;
const EXTENSION_SEGMENT = /.\.[A-Za-z0-9]{1,10}$/;

interface ObservedPaths {
  /** Concrete file and folder paths, newest observation first. */
  readonly paths: readonly string[];
  /** Absolute directories, newest observation first. */
  readonly folders: readonly string[];
}

export interface ThreadPathContext {
  /** Concrete observed paths matching the clicked relative name, most relevant first. */
  candidates: string[];
  /** Observed absolute folders outside the thread's folder, most recent first. */
  extraFolders: string[];
}

const TURN_PATHS = new WeakMap<readonly TurnBlock[], ObservedPaths>();
const THREAD_PATHS = new WeakMap<readonly TimelineItem[], ObservedPaths>();

function normSlash(raw: string): string {
  return raw.trim().replace(/\\+/g, "/").replace(/\/{2,}/g, "/");
}

function foldKey(path: string): string {
  const clean = normSlash(path).replace(/\/+$/, "");
  return /^[a-z]:\//i.test(clean) ? clean.toLowerCase() : clean;
}

function isGitInternal(path: string): boolean {
  const parts = normSlash(path).split("/").filter(Boolean);
  return parts.some((part) => part.replace(/[. ]+$/, "").toLowerCase() === ".git");
}

function isShallowRoot(path: string): boolean {
  const clean = normSlash(path).replace(/\/+$/, "");
  if (!clean || clean === "~") return true;
  if (/^[A-Za-z]:$/i.test(clean)) return true;
  const parts = clean.split("/").filter(Boolean);
  // Skip bare drive roots (`C:/Users`), Unix root dirs (`/Users`, `/home`), etc.
  if (/^[A-Za-z]:$/i.test(parts[0] ?? "")) return parts.length <= 2;
  return parts.length <= 1;
}

function stripTrailingPunctuation(raw: string): string {
  return raw.replace(/[.,:;!?)\]}]+$/, "");
}

function parentDirOf(path: string): string | null {
  const clean = normSlash(path).replace(/\/+$/, "");
  const slash = clean.lastIndexOf("/");
  if (slash <= 0) return null;
  const parent = clean.slice(0, slash);
  if (/^[A-Za-z]:$/i.test(parent)) return null;
  return parent;
}

function looksLikeFolder(raw: string, key: string): boolean {
  if (/[\\/]$/.test(raw.trim())) return true;
  const name = key.slice(key.lastIndexOf("/") + 1);
  return Boolean(name) && !EXTENSION_SEGMENT.test(name);
}

class PathCollector {
  private readonly rawPaths: string[] = [];
  private readonly rawFolders: string[] = [];

  addPath(raw: string, { forceFolder = false }: { forceFolder?: boolean } = {}): void {
    const trimmed = raw.trim();
    if (!trimmed || trimmed.length > 500 || /[\u0000-\u001f]/.test(trimmed)) return;
    if (/^(?:https?|mailto|data|javascript|blob|thread|artifact):/i.test(trimmed)) return;
    const fromUri = trimmed.toLowerCase().startsWith("file:") ? nativePathFromMarkdownUrl(trimmed) : trimmed;
    if (!fromUri) return;
    const { path: located } = splitLocation(fromUri);
    const cleaned = normSlash(located);
    const key = cleaned.replace(/\/+$/, "");
    if (!key || key === "." || key === ".." || /^[A-Za-z]:$/i.test(key)) return;
    if (isGitInternal(key)) return;

    const absolute = isAbsoluteChatPath(key);
    const folder = forceFolder || looksLikeFolder(located, key);

    if (folder) {
      if (absolute && !isShallowRoot(key)) this.rawFolders.push(key);
      // Extensionless files (e.g. Makefile) and explicit folder paths stay matchable as paths too.
      this.rawPaths.push(key);
      return;
    }

    this.rawPaths.push(key);
    if (absolute) {
      const parent = parentDirOf(key);
      if (parent && !isShallowRoot(parent)) this.rawFolders.push(parent);
    }
  }

  scanText(text: string, { includeLinePaths = false }: { includeLinePaths?: boolean } = {}): void {
    if (!text) return;
    const sample = text.length > OUTPUT_HEAD_CHARS + OUTPUT_TAIL_CHARS
      ? `${text.slice(0, OUTPUT_HEAD_CHARS)}\n${text.slice(-OUTPUT_TAIL_CHARS)}`
      : text;

    if (sample.includes("file:///") || sample.includes("FILE:///")) {
      for (const match of sample.matchAll(FILE_URI)) {
        this.addPath(stripTrailingPunctuation(match[0]));
      }
    }
    if (sample.includes(":\\") || sample.includes(":/")) {
      for (const match of sample.matchAll(QUOTED_WINDOWS_PATH)) {
        this.addPath(match[2].trim());
      }
      if (includeLinePaths) {
        for (const match of sample.matchAll(LINE_WINDOWS_PATH)) {
          this.addPath(match[1].trim());
        }
      }
      for (const match of sample.matchAll(UNQUOTED_WINDOWS_PATH)) {
        this.addPath(stripTrailingPunctuation(match[1]));
      }
    }
    if (sample.includes("/")) {
      for (const match of sample.matchAll(QUOTED_UNIX_PATH)) {
        this.addPath(match[2].trim());
      }
      for (const match of sample.matchAll(UNQUOTED_UNIX_PATH)) {
        this.addPath(stripTrailingPunctuation(match[1]));
      }
    }
    if (sample.includes("~/") || sample.includes("~\\")) {
      for (const match of sample.matchAll(HOME_PATH)) {
        this.addPath(stripTrailingPunctuation(match[1]));
      }
    }
  }

  scanMarkdown(markdown: string): void {
    if (!markdown) return;
    if (markdown.includes("`")) {
      for (const ref of fileRefsInMarkdown(markdown)) {
        if (ref.includes("/") || ref.includes("\\")) this.addPath(ref);
      }
    }
    if (markdown.includes("](")) {
      for (const match of markdown.matchAll(LINK_TARGET)) {
        const local = localPathFromChatHref(match[1] ?? match[2]);
        if (local) this.addPath(local);
      }
    }
    if (markdown.includes("/") || markdown.includes("\\")) {
      for (const dir of namedFolders(markdown)) {
        this.addPath(dir, { forceFolder: true });
      }
    }
    this.scanText(markdown);
  }

  scanToolInput(input: unknown): void {
    if (typeof input === "string") {
      this.scanText(input);
      return;
    }
    if (!input || typeof input !== "object" || Array.isArray(input)) return;
    const obj = input as Record<string, unknown>;

    for (const key of FOLDER_PATH_KEYS) {
      const value = obj[key];
      if (typeof value === "string" && value.trim()) this.addPath(value, { forceFolder: true });
    }
    for (const key of DIRECT_PATH_KEYS) {
      const value = obj[key];
      if (typeof value === "string" && value.trim()) this.addPath(value);
    }
    if (Array.isArray(obj.changes)) {
      for (const entry of obj.changes) {
        if (entry && typeof entry === "object" && typeof (entry as Record<string, unknown>).path === "string") {
          this.addPath(String((entry as Record<string, unknown>).path));
        }
      }
    }
    if (Array.isArray(obj.files)) {
      for (const entry of obj.files) {
        if (typeof entry === "string") this.addPath(entry);
        else if (entry && typeof entry === "object") {
          const rec = entry as Record<string, unknown>;
          if (typeof rec.path === "string") this.addPath(rec.path);
          else if (typeof rec.file_path === "string") this.addPath(rec.file_path);
        }
      }
    }
    for (const key of COMMAND_KEYS) {
      const value = obj[key];
      if (typeof value === "string") this.scanText(value);
      else if (Array.isArray(value)) this.scanText(value.map(String).join(" "));
    }
    if (Array.isArray(obj.args)) {
      this.scanText(obj.args.map(String).join(" "));
    }
  }

  scanToolOutput(output: unknown, depth = 0): void {
    if (depth > 4 || output == null) return;
    if (typeof output === "string") {
      this.scanText(output, { includeLinePaths: true });
      return;
    }
    if (Array.isArray(output)) {
      for (const item of output.slice(0, 64)) this.scanToolOutput(item, depth + 1);
      return;
    }
    if (typeof output === "object") {
      const entries = Object.entries(output as Record<string, unknown>).slice(0, 64);
      for (const [key, value] of entries) {
        if (typeof value === "string") {
          if (DIRECT_PATH_KEYS.includes(key as (typeof DIRECT_PATH_KEYS)[number])) this.addPath(value);
          else if (FOLDER_PATH_KEYS.includes(key as (typeof FOLDER_PATH_KEYS)[number])) this.addPath(value, { forceFolder: true });
          else this.scanText(value, { includeLinePaths: true });
        } else {
          this.scanToolOutput(value, depth + 1);
        }
      }
    }
  }

  scanBlocks(blocks: readonly TurnBlock[]): void {
    for (const block of blocks) {
      if (block.kind === "text" || block.kind === "reasoning") {
        this.scanMarkdown(block.text);
        continue;
      }
      if (block.kind !== "tool") continue;
      this.scanToolInput(block.input);
      if (block.output !== null) this.scanToolOutput(block.output);
      if (block.subagent?.blocks.length) this.scanBlocks(block.subagent.blocks);
    }
  }

  finish(): ObservedPaths {
    const dedupeNewestFirst = (list: string[]): string[] => {
      const seen = new Set<string>();
      const out: string[] = [];
      for (let i = list.length - 1; i >= 0; i -= 1) {
        const value = list[i];
        const key = foldKey(value);
        if (!key || seen.has(key)) continue;
        seen.add(key);
        out.push(value);
      }
      return out;
    };
    return Object.freeze({
      paths: Object.freeze(dedupeNewestFirst(this.rawPaths)),
      folders: Object.freeze(dedupeNewestFirst(this.rawFolders)),
    });
  }
}

function collectTurnObservedPaths(blocks: readonly TurnBlock[]): ObservedPaths {
  const known = TURN_PATHS.get(blocks);
  if (known) return known;
  const collector = new PathCollector();
  collector.scanBlocks(blocks);
  const result = collector.finish();
  TURN_PATHS.set(blocks, result);
  return result;
}

function collectThreadObservedPaths(items: readonly TimelineItem[]): ObservedPaths {
  const known = THREAD_PATHS.get(items);
  if (known) return known;
  const collector = new PathCollector();
  for (const item of items) {
    if (item.type === "turn") {
      collector.scanBlocks(item.blocks);
    } else if (item.type === "user") {
      if (item.text) collector.scanMarkdown(item.text);
      for (const att of item.attachments ?? []) {
        const record = att as unknown as Record<string, unknown>;
        if (typeof record.path === "string") collector.addPath(record.path);
        if (typeof record.reference === "string") collector.addPath(record.reference);
      }
    }
  }
  const result = collector.finish();
  THREAD_PATHS.set(items, result);
  return result;
}

function matchesSuffix(observed: string, target: string, caseInsensitive: boolean): boolean {
  const cleanObs = normSlash(observed).replace(/\/+$/, "");
  const left = caseInsensitive ? cleanObs.toLowerCase() : cleanObs;
  const right = caseInsensitive ? target.toLowerCase() : target;
  return left === right || left.endsWith(`/${right}`);
}

/** Extract ancestor folder prefix ending in `/target` when the user clicked a folder ref (`scripts/`). */
function matchFolderPrefix(observed: string, target: string, caseInsensitive: boolean): string | null {
  const cleanObs = normSlash(observed).replace(/\/+$/, "");
  if (matchesSuffix(cleanObs, target, caseInsensitive)) return cleanObs;
  const needle = `/${target}/`;
  const hay = caseInsensitive ? cleanObs.toLowerCase() : cleanObs;
  const idx = hay.lastIndexOf(caseInsensitive ? needle.toLowerCase() : needle);
  if (idx < 0) return null;
  return cleanObs.slice(0, idx + needle.length - 1);
}

/**
 * Match a relative path clicked in a thread against paths and external folders
 * already observed in the current turn and the wider thread.
 */
export function resolveThreadPathContext(
  clickedPath: string,
  folder: string,
  answerFolders: readonly string[],
  turn: TurnItem | null,
  items: readonly TimelineItem[] | null,
): ThreadPathContext {
  const trimmed = clickedPath.trim();
  if (!trimmed || isAbsoluteChatPath(trimmed)) return { candidates: [], extraFolders: [] };

  const wantsFolder = /[\\/]$/.test(trimmed);
  const target = fileRefKey(trimmed).replace(/^\.\//, "");
  if (!target) return { candidates: [], extraFolders: [] };

  const scopes: ObservedPaths[] = [];
  if (turn) scopes.push(collectTurnObservedPaths(turn.blocks));
  if (items?.length) scopes.push(collectThreadObservedPaths(items));
  if (!scopes.length) return { candidates: [], extraFolders: [] };

  const defaultAbs = folder ? absoluteFilePath(trimmed, folder) : "";
  const defaultKey = defaultAbs ? foldKey(defaultAbs) : "";
  const seenCandidates = new Set<string>(defaultKey ? [defaultKey] : []);
  const candidates: string[] = [];

  const pushCandidate = (resolved: string) => {
    const key = foldKey(resolved);
    if (!key || seenCandidates.has(key)) return;
    seenCandidates.add(key);
    candidates.push(resolved);
  };

  for (const scope of scopes) {
    // Exact-case matches first, then case-insensitive matches (Windows/mixed case).
    for (const loose of [false, true]) {
      for (const obs of scope.paths) {
        if (candidates.length >= MAX_CANDIDATES) break;
        const resolved = isAbsoluteChatPath(obs) ? obs : folder ? absoluteFilePath(obs, folder) : obs;
        if (wantsFolder) {
          const hit = matchFolderPrefix(resolved, target, loose);
          if (hit) pushCandidate(hit);
        } else if (matchesSuffix(resolved, target, loose)) {
          pushCandidate(resolved);
        }
      }
      if (wantsFolder) {
        for (const dir of scope.folders) {
          if (candidates.length >= MAX_CANDIDATES) break;
          const hit = matchFolderPrefix(dir, target, loose);
          if (hit) pushCandidate(hit);
        }
      }
    }
    if (candidates.length >= MAX_CANDIDATES) break;
  }

  const seenFolders = new Set<string>();
  if (folder) seenFolders.add(foldKey(folder));
  for (const dir of answerFolders) {
    if (dir) seenFolders.add(foldKey(dir));
  }
  const extraFolders: string[] = [];
  for (const scope of scopes) {
    for (const dir of scope.folders) {
      if (extraFolders.length >= MAX_EXTRA_FOLDERS) break;
      const key = foldKey(dir);
      if (!key || seenFolders.has(key) || isShallowRoot(dir)) continue;
      seenFolders.add(key);
      extraFolders.push(dir);
    }
    if (extraFolders.length >= MAX_EXTRA_FOLDERS) break;
  }

  return { candidates, extraFolders };
}
