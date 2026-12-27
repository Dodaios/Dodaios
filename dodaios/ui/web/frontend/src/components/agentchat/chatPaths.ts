import { createContext, type ComponentType, type DragEvent } from "react";
import { setWorkspaceDragPaths, type ChatDragRef } from "@/components/agentic/paneDrop";
import { CHAT_FILE_DRAG_MIME } from "@/components/agentic/threads/fileMentions";

/**
 * Opens a file or folder an answer names, beside the conversation, at `line`
 * when the answer named one (`src/app.ts:42`).
 *
 * A thread provides it, so a path the agent wrote opens in the side panel.
 * `folders` are the folders the same answer names in full, where a relative
 * name is looked for when the thread's folder does not hold it.
 * Where nothing provides it (the Dodaios chat), paths stay plain text and
 * linked paths keep opening on the computer.
 */
export const ChatPathOpener = createContext<((path: string, line?: number, folders?: string[]) => void) | null>(null);

/**
 * Starts reading what `ChatPathOpener` would open for the same path, so the
 * click shows it at once: on hover a guess, on a press (`opening`) for sure.
 * A thread provides it next to its opener; elsewhere it is null.
 */
export const ChatPathPrefetch = createContext<((path: string, opening: boolean, folders?: string[]) => void) | null>(null);

/** Drag payload for a file or folder reference inside a chat answer. */
export interface ChatDragInfo {
  /** Best-known filesystem path written into the workspace drag receipt. */
  path: string;
  /** Optional unresolved reference when `path` may need project lookup on drop. */
  chatRef?: ChatDragRef;
}

/**
 * Resolves a file reference inside a thread's answer into a draggable workspace
 * path, so dragging a file chip or local link out of chat output attaches it to
 * a composer or terminal pane.
 */
export const ChatPathDrag = createContext<((path: string, folders?: string[]) => ChatDragInfo | null) | null>(null);

/** Start a workspace file drag for a file link inside chat output. */
export function startChatPathDrag(event: DragEvent, info: ChatDragInfo): void {
  if (!setWorkspaceDragPaths(event.dataTransfer, [info.path], info.chatRef)) {
    event.preventDefault();
    return;
  }
  const folder = /[\\/]$/.test(info.chatRef?.rawPath ?? info.path);
  event.dataTransfer.setData(
    CHAT_FILE_DRAG_MIME,
    JSON.stringify({
      path: info.path,
      ...(folder ? { folder: true } : {}),
      ...(info.chatRef ? { chatRef: info.chatRef } : {}),
    }),
  );
  event.dataTransfer.setData("text/plain", info.path);
  event.dataTransfer.effectAllowed = "copy";
}

/** True when `path` is already rooted (drive letter, leading slash, or `~`). */
export function isAbsoluteChatPath(path: string): boolean {
  return /^(?:[a-z]:[\\/]|[\\/]|~(?:[\\/]|$))/i.test(path.trim());
}

/**
 * The folder a chat's file links are relative to: a thread's project folder,
 * the chat's working directory. "" when the chat has none — a relative link
 * then resolves the way `/open-path` always did (Downloads, Desktop, Documents).
 */
export const ChatLinkCwd = createContext("");

/**
 * The coloured file-type glyph a thread draws in front of a file an answer
 * names. The thread hands it in, so the glyph sheet loads with the IDE and not
 * with every chat that shows Markdown; without it a plain file mark stands in.
 */
export const ChatFileIcon = createContext<ComponentType<{ path: string; className?: string }> | null>(null);

/** Line counts (`+added −removed`) for a changed file an answer names. */
export interface FileChangeStat {
  added: number;
  removed: number;
}

/**
 * Resolves added/removed line counts for a file reference inside a thread's
 * answer when that file changed, or null when unchanged.
 */
export const ChatFileStat = createContext<((path: string, folders?: string[]) => FileChangeStat | null) | null>(null);

/** Where in a file a reference points: a line, a column, the last line of a range. */
export interface FileLocation {
  line?: number;
  column?: number;
  endLine?: number;
}

/** A file or folder an answer names, and where in it. */
export interface FileRef extends FileLocation {
  path: string;
}

/** Extensions a bare name (`todo.md`) must end in to read as a file, not as code (`item.text`). */
const FILE_EXTENSIONS = new Set([
  // text and data
  "md", "markdown", "mdx", "txt", "log", "csv", "tsv", "json", "jsonc", "jsonl", "ndjson", "yaml", "yml",
  "toml", "ini", "cfg", "conf", "env", "xml", "html", "htm", "css", "scss", "sass", "less", "svg",
  "lock", "rst", "tex", "sql", "db", "sqlite", "proto", "graphql", "gql", "srt", "vtt",
  // code
  "py", "pyi", "ipynb", "ts", "tsx", "mts", "cts", "js", "jsx", "mjs", "cjs", "vue", "svelte", "astro",
  "rs", "go", "java", "kt", "kts", "swift", "c", "h", "cpp", "cc", "cxx", "hpp", "cs", "rb", "php",
  "lua", "dart", "scala", "r", "pl", "ex", "exs", "erl", "hs", "zig", "nim", "sh", "bash", "zsh",
  "fish", "ps1", "psm1", "psd1", "bat", "cmd", "gradle", "spec", "patch", "diff",
  // media and documents
  "png", "jpg", "jpeg", "gif", "webp", "bmp", "ico", "avif", "heic", "tif", "tiff", "pdf",
  "mp3", "wav", "ogg", "oga", "m4a", "aac", "flac", "opus", "mp4", "m4v", "webm", "mov", "mkv", "avi",
  "docx", "doc", "odt", "rtf", "xlsx", "xls", "ods", "pptx", "ppt", "odp", "epub",
  // archives and programs
  "zip", "gz", "tgz", "tar", "7z", "rar", "exe", "msi", "dmg", "pkg", "deb", "rpm", "whl", "apk",
]);

/** Dot files a bare name may be: `.env`, `.gitignore`. */
const DOT_FILES = /^\.(?:env(?:\.[\w-]+)?|gitignore|gitattributes|gitmodules|editorconfig|npmrc|nvmrc|prettierrc|eslintrc(?:\.\w+)?|dockerignore|bashrc|zshrc|profile)$/i;

/** First folders of an absolute Unix path that are real places, not routes (`/api/x`). */
const UNIX_ROOTS = new Set([
  "home", "users", "tmp", "var", "etc", "opt", "usr", "mnt", "media", "srv", "root", "private",
  "volumes", "library", "applications", "workspace", "workspaces", "data", "app", "code", "src",
]);

/**
 * `:42`, `:42:7`, `:42-64`, `#L42`, `#L42C7`, `#L42-L64`, `(42,7)`: where in
 * the file, not part of its name. Groups: line, column, last line, for each form.
 */
const LOCATION_SUFFIX = /(?:#L([1-9]\d*)(?:C([1-9]\d*)|-L?([1-9]\d*))?|:([1-9]\d*)(?::([1-9]\d*)|-([1-9]\d*))?|\(([1-9]\d*)(?:,([1-9]\d*))?\))$/;

/** A path and the place in it its end names (`src/app.ts:42` → `src/app.ts`, line 42). */
export function splitLocation(raw: string): FileRef {
  const text = raw.trim();
  const match = LOCATION_SUFFIX.exec(text);
  if (!match) return { path: text };
  const line = Number(match[1] ?? match[4] ?? match[7]);
  const column = Number(match[2] ?? match[5] ?? match[8] ?? 0);
  const endLine = Number(match[3] ?? match[6] ?? 0);
  return {
    path: text.slice(0, match.index),
    line,
    ...(column ? { column } : {}),
    ...(endLine > line ? { endLine } : {}),
  };
}

/** The file or folder an inline code span names, with the line it points at; null for code. */
export function fileRefInCode(raw: string): FileRef | null {
  const path = pathInCode(raw);
  if (!path) return null;
  const { path: _written, ...location } = splitLocation(raw);
  return { path, ...location };
}

const NAME_PART = /^[\w.@+~-]+$/;

function extensionOf(name: string): string {
  const dot = name.lastIndexOf(".");
  return dot > 0 ? name.slice(dot + 1).toLowerCase() : "";
}

/**
 * The file or folder an inline code span names (`todo.md`, `src/app.ts:12`,
 * `C:\Users\me\Downloads\clip.mp4`, `docs/`), without its line, or null when
 * the span is code, a command or a branch name.
 */
export function pathInCode(raw: string): string | null {
  const text = raw.trim();
  if (!text || text.length > 400 || /[\u0000-\u001f<>"|*?]/.test(text)) return null;
  const path = text.replace(LOCATION_SUFFIX, "");
  if (!path) return null;
  // Windows, absolute: always a place on this computer, spaces and all.
  if (/^[A-Za-z]:[\\/]./.test(path)) return path;
  if (/\s/.test(path) || /^[a-z][a-z0-9+.-]*:/i.test(path)) return null;
  const parts = path.replace(/\\/g, "/").split("/");
  const name = parts[parts.length - 1];
  const folder = name === "";
  const named = parts.filter((part, index) => part !== "" || index === parts.length - 1);
  if (named.slice(0, folder ? -1 : undefined).some((part) => part !== "." && part !== ".." && part !== "~" && !NAME_PART.test(part))) return null;
  const extension = extensionOf(name);
  // The home folder: `~/Downloads/notes.md`, `~/projects/`.
  if (path.startsWith("~/") || path.startsWith("~\\")) return parts.length > 1 && (parts[1] ?? "") !== "" ? path : null;
  if (path.startsWith("/")) {
    if (path.startsWith("//")) return null;
    const first = (parts[1] ?? "").toLowerCase();
    // `/api/settings` is a route and `/compact` a command; a real place starts at a real root.
    return parts.length > 2 && (UNIX_ROOTS.has(first) || FILE_EXTENSIONS.has(extension)) ? path : null;
  }
  if (path.startsWith("@")) return null; // an import alias (`@/lib/utils`) or a package
  if (parts.length > 1) {
    // `src/components/` is a folder; `src/app.ts` a file; `fix/bar-edges` a branch.
    if (folder) return parts.slice(0, -1).every((part) => part !== "") ? path : null;
    return /[a-z]/i.test(extension) && extension.length <= 10 ? path : null;
  }
  return FILE_EXTENSIONS.has(extension) || DOT_FILES.test(name) ? path : null;
}

/** A page to look at rather than code to read: its link opens in a browser. */
export function isHtmlPath(path: string): boolean {
  return /\.html?$/i.test(path.trim());
}
