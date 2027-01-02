import { defaultUrlTransform } from "react-markdown";

import { splitLocation } from "./chatPaths";

const LOCAL_PREFIX = "#jarvis-local=";
const THREAD_PREFIX = "#jarvis-thread=";
const PAGE_PREFIX = "#jarvis-page=";

export type ChatLinkAction =
  | { type: "local"; path: string }
  | { type: "external"; url: string }
  | { type: "stay" }
  | { type: "allow" };

function decodePath(value: string): string {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

/** `file:///C:/x` and `file:///home/x` become a native path. Network hosts do not. */
function pathFromFileUri(value: string): string | null {
  const rest = value.replace(/^file:/i, "");
  if (!rest.startsWith("//")) return decodePath(rest) || null;
  const hostAndPath = rest.slice(2);
  const slash = hostAndPath.indexOf("/");
  const host = slash === -1 ? hostAndPath : hostAndPath.slice(0, slash);
  const path = slash === -1 ? "" : hostAndPath.slice(slash);
  if (/^[A-Za-z]:$/.test(host)) return decodePath(host + path) || null;
  if (host && host.toLowerCase() !== "localhost") return null;
  const decoded = decodePath(path);
  return /^\/[A-Za-z]:[\\/]/.test(decoded) ? decoded.slice(1) : decoded || null;
}

function stripAngles(raw: string): string {
  const text = raw.trim();
  if (text.length >= 2 && text.startsWith("<") && text.endsWith(">")) return text.slice(1, -1).trim();
  return text;
}

/**
 * A linked name such as `notes.md`, `photo.png` or `folder/clip.mp4`.
 * Web addresses and app downloads are not files on this computer.
 */
export function looksLikeLocalFile(raw: string): boolean {
  const text = stripAngles(raw);
  if (!text || text.length > 240 || /[\u0000\r\n]/.test(text)) return false;
  if (/^[a-z][a-z0-9+.-]*:/i.test(text)) return false;
  if (text.startsWith("/api/") || text === "/api" || text.startsWith("//")) return false;
  const parts = text.replace(/\\/g, "/").split("/");
  if (parts.some(part => part === ".." || part === "")) return false;
  const name = parts[parts.length - 1] ?? "";
  return /^[^\\/:*?"<>|]+\.[A-Za-z0-9]{1,12}$/.test(name);
}

/**
 * Absolute local path written in a chat link, or null when the address is
 * something else (a web URL, a relative name, an app download).
 */
export function nativePathFromMarkdownUrl(raw: string): string | null {
  let text = stripAngles(raw);
  if (!text || /[\u0000\r\n]/.test(text)) return null;
  const lower = text.toLowerCase();
  if (
    lower.startsWith("http://") ||
    lower.startsWith("https://") ||
    lower.startsWith("javascript:") ||
    lower.startsWith("vbscript:") ||
    lower.startsWith("data:") ||
    lower.startsWith("mailto:")
  ) {
    return null;
  }
  if (lower.startsWith("file:")) {
    const converted = pathFromFileUri(text);
    if (!converted) return null;
    text = converted;
  }
  if (text.startsWith("\\\\") || text.startsWith("//")) return null;
  if (/^\/[A-Za-z]:[\\/]/.test(text)) return text.slice(1);
  if (/^~(?:[\\/]|%5c)/i.test(text)) return text;
  if (/^[A-Za-z]:(?:[\\/]|%5c)/i.test(text)) return text;
  if (text.startsWith("/") && text !== "/api" && !text.startsWith("/api/")) return text;
  return null;
}

/** Full path when the link has one, otherwise a bare filename worth opening. */
export function openableLinkTarget(raw: string): string | null {
  const native = nativePathFromMarkdownUrl(raw);
  if (native) {
    const path = /^file:/i.test(stripAngles(raw)) ? native : decodePath(native);
    return nativePathFromMarkdownUrl(path);
  }
  const path = decodePath(stripAngles(raw));
  if (looksLikeLocalFile(path)) return path;
  // An explicit relative path or a trailing slash can name an extensionless folder.
  if (/^(?:\.\.?[\\/]|[^\\/]+.*[\\/]$)/.test(path)
    && !/[\u0000-\u001f:*?"<>|#]/.test(path)
    && !path.replace(/\\/g, "/").includes("//")) return path;
  return null;
}

/** A local file with the line it points at (`src/app.ts#L42`, `notes.md:3`), kept as written. */
function locatedLinkTarget(raw: string): string | null {
  const text = stripAngles(raw);
  const { path, line } = splitLocation(text);
  if (!line) return null;
  const target = openableLinkTarget(path);
  return target ? target + text.slice(path.length) : null;
}

/**
 * The coding thread a chat link names: `thread:<session id>`, or `thread:` and
 * the thread's code. This is how an answer points at a coding agent; the chat
 * draws it as the thread's title with the agent's logo. Null for every other
 * address.
 */
export function threadRefFromMarkdownUrl(raw: string): string | null {
  const match = /^thread:#?([0-9a-z]{4,64})$/i.exec(stripAngles(raw));
  return match ? match[1].toLowerCase() : null;
}

/**
 * The page in the Artifacts section a chat link names, as `slug::path`:
 * `artifact:<slug>::<path>` (what the tools hand the assistant to cite), or
 * the page's own address under `/api/outputs/…/page`. The chat draws it as
 * the page's name with a page mark and opens it in the Artifacts section
 * instead of loading the address in this window. Null for every other address.
 */
export function pageRefFromMarkdownUrl(raw: string): string | null {
  const text = stripAngles(raw);
  const named = /^artifact:([^\s:/?#]+)::([^\s?#]+)$/i.exec(text);
  if (named) return `${named[1]}::${decodePath(named[2])}`;
  const served = /^(?:https?:\/\/(?:127\.0\.0\.1|localhost)(?::\d+)?)?\/api\/outputs\/([^/?#]+)\/files\/([^?#]+)\/(?:page|view)(?:[?#].*)?$/i.exec(text);
  if (served) return `${decodePath(served[1])}::${decodePath(served[2])}`;
  return null;
}

/** Keep a local path on a hash so the desktop window cannot navigate to it. */
export function chatUrlTransform(url: string): string {
  // Before the default transform, which drops every scheme it does not know.
  const thread = threadRefFromMarkdownUrl(url);
  if (thread) return THREAD_PREFIX + thread;
  const page = pageRefFromMarkdownUrl(url);
  if (page) return PAGE_PREFIX + encodeURIComponent(page);
  const local = openableLinkTarget(url) || locatedLinkTarget(url);
  if (local) return LOCAL_PREFIX + encodeURIComponent(local);
  return defaultUrlTransform(url);
}

/** The thread reference a transformed chat link carries, or null. */
export function threadRefFromChatHref(href: string): string | null {
  if (!href.startsWith(THREAD_PREFIX)) return null;
  return href.slice(THREAD_PREFIX.length) || null;
}

/** The page (`slug::path`) a transformed chat link carries, or null. */
export function pageRefFromChatHref(href: string): string | null {
  if (!href.startsWith(PAGE_PREFIX)) return null;
  return decodePath(href.slice(PAGE_PREFIX.length)) || null;
}

export function localPathFromChatHref(href: string): string | null {
  if (!href.startsWith(LOCAL_PREFIX)) return null;
  const path = decodePath(href.slice(LOCAL_PREFIX.length));
  return path || null;
}

/**
 * What a click on a chat link should do.
 *
 * `stay` means: do not load this address in the window. An empty href reloads
 * the current page, and a relative file name is served back as the app itself.
 */
export function chatLinkAction(href: string, label = ""): ChatLinkAction {
  // The computer opens a file, not a line in it: `app.ts:42` opens `app.ts`.
  const linked = localPathFromChatHref(href);
  const local = (linked && splitLocation(linked).path) || openableLinkTarget(href);
  if (local) return { type: "local", path: local };
  if (/^https?:\/\//i.test(href)) return { type: "external", url: href };
  if (href.startsWith("//")) return { type: "external", url: `https:${href}` };
  if (href.startsWith("mailto:") || href.startsWith("/api/")) return { type: "allow" };
  const named = openableLinkTarget(label);
  if (named) return { type: "local", path: named };
  return { type: "stay" };
}

/**
 * The coding threads a text already links to, as the references it names
 * them by (a session id or a thread's code, lower case).
 */
export function linkedThreadRefs(markdown: string): string[] {
  return Array.from(markdown.matchAll(/\]\(\s*<?thread:#?([0-9a-z]{4,64})>?\s*\)/gi), (match) => match[1].toLowerCase());
}

/** Whether a text links to this thread, by its session id or by its code. */
export function linksThread(refs: readonly string[], threadId: string): boolean {
  const id = threadId.toLowerCase();
  return refs.some((ref) => id === ref || id.startsWith(ref));
}

/** A thread's code in running text: `#` and six hex characters, at least one a letter. */
const BARE_THREAD_CODE = /(^|[\s(„“"'«‚‘])#([0-9a-f]{6})(?![0-9a-z_-])/gi;
/** What running text must not touch: inline code, a link, a web address. */
const UNTOUCHED = /(`+)[\s\S]*?\1|!?\[[^\]\n]*\]\([^)\n]*\)|<[^>\s]+>|https?:\/\/\S+/g;
const FENCE_LINE = /^ {0,3}(`{3,}|~{3,})/;

function linkCodesInProse(text: string): string {
  return text.replace(BARE_THREAD_CODE, (whole, lead: string, code: string) =>
    /[a-f]/i.test(code) ? `${lead}[#${code}](thread:${code.toLowerCase()})` : whole);
}

/**
 * Apply `transform` to every plain-prose stretch of `markdown`, leaving fenced
 * code blocks, inline code, Markdown links, autolinks, and bare URLs untouched.
 */
export function rewriteMarkdownProse(markdown: string, transform: (stretch: string) => string): string {
  const out: string[] = [];
  let fence: string | null = null;
  for (const line of markdown.split("\n")) {
    const mark = FENCE_LINE.exec(line)?.[1];
    if (fence) {
      if (mark && mark[0] === fence[0] && mark.length >= fence.length && line.trim() === mark) fence = null;
      out.push(line);
      continue;
    }
    if (mark) {
      fence = mark;
      out.push(line);
      continue;
    }
    let result = "";
    let last = 0;
    for (const match of line.matchAll(UNTOUCHED)) {
      const idx = match.index ?? 0;
      result += transform(line.slice(last, idx)) + match[0];
      last = idx + match[0].length;
    }
    out.push(result + transform(line.slice(last)));
  }
  return out.join("\n");
}

/**
 * A coding agent's code written as plain text ("#bddece") becomes a link to
 * its thread. The chat draws such a link as plain text until the thread is
 * found (`CodingAgentLink`), so a colour or any other code stays as it was.
 * Code blocks, inline code, links and web addresses are left alone.
 */
export function linkBareThreadCodes(markdown: string): string {
  if (!markdown.includes("#")) return markdown;
  return rewriteMarkdownProse(markdown, linkCodesInProse);
}
