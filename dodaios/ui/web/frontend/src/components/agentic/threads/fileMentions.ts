/**
 * Files dragged out of chat output into a thread composer.
 *
 * Mirrors `threadMentions.ts`: a dragged file lands at the drop caret as
 * `@<filename>`, drawn inline by `MagicWordText` with its file-type icon in
 * the `@` slot and its name in the accent colour (matching `FileRefChip`).
 * On send each token becomes a Markdown file link (`[name](path)`) so every
 * runner receives the real path and the sent user bubble draws the same link.
 */

import type { ChatDragRef } from "@/components/agentic/paneDrop";

export const CHAT_FILE_DRAG_MIME = "application/x-jarvis-chat-file";

export interface FileMention {
  /** Short name shown after `@` inside the composer (`ChatMarkdown.tsx`). */
  label: string;
  /** Resolved path sent in the Markdown link (repo-relative when inside cwd). */
  path: string;
  /** True when this reference points at a folder (`dist/`). */
  folder?: boolean;
}

export interface FileMentionSpan {
  start: number;
  end: number;
  file: FileMention;
}

export interface ChatFileDragPayload {
  path: string;
  folder?: boolean;
  chatRef?: ChatDragRef;
}

const LABEL_CHARS = 120;

/** Basename of a file or folder path, for the inline composer label. */
export function fileBaseName(path: string): string {
  const clean = path.trim().replace(/\\/g, "/").replace(/\/+$/, "");
  const slash = clean.lastIndexOf("/");
  return slash >= 0 ? clean.slice(slash + 1) : clean;
}

/** Unique inline label for a dragged file inside one composer draft. */
export function fileMentionLabel(path: string, taken: readonly string[] = []): string {
  const base = fileBaseName(path) || "file";
  let label = base.replace(/[[\]()@\n\r\t]/g, " ").split(/\s+/).filter(Boolean).join(" ");
  if (label.length > LABEL_CHARS) label = `${label.slice(0, LABEL_CHARS - 1)}…`;
  label = label || "file";
  if (!taken.includes(label)) return label;
  for (let n = 2; ; n++) {
    const numbered = `${label} ${n}`;
    if (!taken.includes(numbered)) return numbered;
  }
}

/** Normalize a resolved absolute path to repo-relative posix when it lies inside `cwd`. */
export function toRelativeMentionPath(path: string, cwd: string): string {
  const cleanPath = path.trim().replace(/\\/g, "/");
  const cleanCwd = cwd.trim().replace(/\\/g, "/").replace(/\/+$/, "");
  if (!cleanCwd) return cleanPath;
  const isWin = /^[a-z]:\//i.test(cleanCwd);
  const lhs = isWin ? cleanPath.toLowerCase() : cleanPath;
  const rhs = isWin ? `${cleanCwd.toLowerCase()}/` : `${cleanCwd}/`;
  if (lhs.startsWith(rhs)) return cleanPath.slice(cleanCwd.length + 1);
  return cleanPath;
}

/** Every place in `text` where a file mention still stands whole. */
export function fileMentionSpans(text: string, files: readonly FileMention[]): FileMentionSpan[] {
  const spans: FileMentionSpan[] = [];
  const byLength = [...files].sort((a, b) => b.label.length - a.label.length);
  const taken = (start: number, end: number) => spans.some((span) => start < span.end && end > span.start);
  for (const file of byLength) {
    const token = `@${file.label}`;
    for (let at = text.indexOf(token); at >= 0; at = text.indexOf(token, at + 1)) {
      const end = at + token.length;
      if (/[\p{L}\p{N}_]/u.test(text.charAt(end))) continue;
      if (!taken(at, end)) spans.push({ start: at, end, file });
    }
  }
  return spans.sort((a, b) => a.start - b.start);
}

/** Format one file mention as a Markdown link (angle-bracketed when the path has spaces or parens). */
function formatFileLink(label: string, path: string): string {
  const safePath = /[\s()<>]/.test(path) ? `<${path}>` : path;
  return `[${label}](${safePath})`;
}

/** The text that is sent: every intact file mention as a Markdown file link. */
export function fileMentionsToLinks(text: string, files: readonly FileMention[]): string {
  let out = "";
  let at = 0;
  for (const span of fileMentionSpans(text, files)) {
    out += text.slice(at, span.start) + formatFileLink(span.file.label, span.file.path);
    at = span.end;
  }
  return out + text.slice(at);
}

const FILE_LINK = /\[([^[\]\n]{1,200})\]\((?:<([^>\n]+)>|([^)\s]+))\)/g;

/** True when a Markdown link destination is a local file/folder path (not a URL or thread link). */
function isLocalFileDestination(dest: string): boolean {
  const clean = dest.trim();
  if (!clean) return false;
  if (/^(?:https?:|mailto:|tel:|thread:|page:|#)/i.test(clean)) return false;
  return true;
}

/** Convert Markdown file links in a recalled message back into inline `@name` mentions. */
export function linksToFileMentions(text: string): { text: string; files: FileMention[] } {
  const files: FileMention[] = [];
  const back = text.replace(FILE_LINK, (whole, label: string, angled?: string, bare?: string) => {
    const dest = (angled ?? bare ?? "").trim();
    if (!isLocalFileDestination(dest)) return whole;
    let existing = files.find((row) => row.path === dest);
    if (!existing) {
      existing = {
        label: fileMentionLabel(label, files.map((row) => row.label)),
        path: dest,
        folder: /[\\/]$/.test(dest) || undefined,
      };
      files.push(existing);
    }
    return `@${existing.label}`;
  });
  return { text: back, files };
}

/** Split a sent user message into plain text and inline local file links. */
export function splitFileLinks(
  text: string,
): Array<{ text: string } | { label: string; path: string; folder: boolean }> {
  const parts: Array<{ text: string } | { label: string; path: string; folder: boolean }> = [];
  let at = 0;
  for (const match of text.matchAll(FILE_LINK)) {
    const dest = (match[2] ?? match[3] ?? "").trim();
    if (!isLocalFileDestination(dest)) continue;
    const start = match.index ?? 0;
    if (start > at) parts.push({ text: text.slice(at, start) });
    parts.push({ label: match[1], path: dest, folder: /[\\/]$/.test(dest) });
    at = start + match[0].length;
  }
  if (at < text.length) parts.push({ text: text.slice(at) });
  return parts;
}

/** Per-thread draft storage for dragged inline file mentions. */
export const draftFileMentions = new Map<string, FileMention[]>();

/** Build or reuse a `FileMention` for a dropped chat file and resolve bare names in the background. */
export function prepareDroppedFileMention(
  payload: ChatFileDragPayload,
  existing: readonly FileMention[],
  cwd: string,
  onResolved: (label: string, resolvedPath: string) => void,
): { mention: FileMention; isNew: boolean } {
  const initialPath = toRelativeMentionPath(payload.path, cwd);
  const known = existing.find((row) => row.path === initialPath || row.path === payload.path);
  if (known) return { mention: known, isNew: false };
  const label = fileMentionLabel(payload.chatRef?.rawPath || payload.path, existing.map((row) => row.label));
  const mention: FileMention = {
    label,
    path: initialPath,
    ...(payload.folder ? { folder: true } : {}),
  };
  if (payload.chatRef) {
    const ref = payload.chatRef;
    void import("./openPathBeside")
      .then((module) => module.resolveDroppedChatPath(ref, cwd))
      .then((resolved) => {
        if (resolved) onResolved(label, toRelativeMentionPath(resolved, cwd));
      }, () => undefined);
  }
  return { mention, isNew: true };
}

/** Read a chat-output file drag payload from a `DataTransfer`, or null if absent/invalid. */
export function readChatFileDrag(dt: DataTransfer | null): ChatFileDragPayload | null {
  if (!dt) return null;
  const raw = dt.getData(CHAT_FILE_DRAG_MIME);
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as Partial<ChatFileDragPayload>;
    if (typeof parsed.path !== "string" || !parsed.path.trim()) return null;
    return {
      path: parsed.path,
      ...(parsed.folder ? { folder: true } : {}),
      ...(parsed.chatRef && typeof parsed.chatRef.rawPath === "string" ? { chatRef: parsed.chatRef } : {}),
    };
  } catch {
    return null;
  }
}
