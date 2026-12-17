import { Children, createContext, lazy, memo, Suspense, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { openExternalUrl } from "@/lib/openExternal";
import { openLocalPath } from "@/lib/openLocalPath";
import { readFence, visualFenceLanguage } from "@/lib/visualFence";
import { CHART_FENCE, endsInOpenFence, parseChartSpec } from "@/lib/chartSpec";
import { chatLinkAction, chatUrlTransform, localPathFromChatHref, pageRefFromChatHref, threadRefFromChatHref } from "./chatLinks";
import { PageLink } from "./PageCard";
import { WebLink } from "./WebLink";
import { webLinkInfo } from "./webLinks";
import { CodingAgentLink } from "@/components/agentic/threads/CodingAgentLink";
import { parseToolResult, ToolResultCard } from "./ToolResultCard";
import { CodeBlock } from "@/components/docs/CodeBlock";
import { localMediaKind, localMediaUrl, MediaPreview, mediaKind, PictureDisplayContext, safeMediaUrl } from "./MediaPreview";
import { ChatLinkCwd, ChatPathOpener, fileRefInCode, isHtmlPath, splitLocation } from "./chatPaths";
import { FileRefChip } from "./FileRefChip";
import { fileRefKey, fileRefsInMarkdown, fileRefSuffixes } from "./fileRefs";

export { MediaPreview, mediaKind, safeMediaUrl } from "./MediaPreview";
export type { MediaKind } from "./MediaPreview";

const RenderedFence = lazy(() => import("@/components/outputs/RenderedFence").then(module => ({ default: module.RenderedFence })));
const RenderedFencePending = lazy(() => import("@/components/outputs/RenderedFence").then(module => ({ default: module.RenderedFencePending })));
// The diagram library is large too: it loads with the first diagram.
const MermaidFence = lazy(() => import("@/components/outputs/MermaidFence").then(module => ({ default: module.MermaidFence })));
// The chart library is large and most answers carry no chart, so it loads with the first one.
const ChartFence = lazy(() => import("@/components/outputs/ChartFence").then(module => ({ default: module.ChartFence })));
const ChartFencePending = lazy(() => import("@/components/outputs/ChartFence").then(module => ({ default: module.ChartFencePending })));

function assetKey(raw: string): string {
  try {
    const url = new URL(raw, "http://chat.local");
    url.hash = "";
    if (url.pathname.startsWith("/api/outputs/")) url.searchParams.delete("disposition");
    return url.href;
  } catch { return raw; }
}

function normalizeWindowsLinkDestination(raw: string): string {
  if (!raw.includes("\\")) return raw;
  const angled = raw.length >= 2 && raw.startsWith("<") && raw.endsWith(">");
  const trimmed = (angled ? raw.slice(1, -1) : raw).trim();
  // Never rewrite UNC shares or host-confusion paths into local paths.
  if (trimmed.startsWith("\\\\") || trimmed.startsWith("//")) return raw;
  const isDrive = /^[A-Za-z]:[\\/]/.test(trimmed);
  const isHome = /^~[\\/]/.test(trimmed);
  const isFileUri = /^file:\/\/\/?[A-Za-z]:[\\/]/i.test(trimmed);
  const isRelativeWindows =
    !/^[a-z][a-z0-9+.-]*:/i.test(trimmed) &&
    !trimmed.startsWith("/") &&
    !trimmed.startsWith("#") &&
    (/^\.\.?\\/.test(trimmed) || !trimmed.includes("/"));
  if (!isDrive && !isHome && !isFileUri && !isRelativeWindows) return raw;
  const normalized = trimmed.replace(/\\/g, "/");
  return angled ? `<${normalized}>` : normalized;
}

/**
 * Normalize Windows backslash link/image destinations before CommonMark parsing.
 * CommonMark consumes `\` before ASCII punctuation (e.g. `\.jarvis`, `\_dir`)
 * even inside `<...>`, and remark-rehype percent-encodes remaining `\` to `%5C`.
 */
function normalizeLocalBackslashLinks(prose: string): string {
  return prose.replace(
    /(`+)[\s\S]*?\1|(\]\(\s*)(<[^>\r\n]+>|[^\s()\r\n]+(?:\([^\s()\r\n]*\)[^\s()\r\n]*)*)((?:\s+(?:"[^"\r\n]*"|'[^'\r\n]*'))?\s*\))/g,
    (whole, codeTicks: string | undefined, open: string | undefined, dest: string | undefined, close: string | undefined) => {
      if (codeTicks || open === undefined || dest === undefined || close === undefined) return whole;
      const normalized = normalizeWindowsLinkDestination(dest);
      return normalized === dest ? whole : `${open}${normalized}${close}`;
    },
  );
}

/** Recognize media tags without executing arbitrary model-authored HTML. */
export function normalizeMediaMarkup(text: string): string {
  const attr = (markup: string, name: string) => markup.match(new RegExp(`\\b${name}\\s*=\\s*["']([^"']*)["']`, "i"))?.[1];
  // Protect CommonMark fences, including tilde fences and a still-streaming
  // block. Rewriting an <img> inside HTML code corrupts the eventual preview.
  const parts: string[] = [""];
  let fence: string | null = null;
  for (const line of text.match(/[^\n]*\n|[^\n]+$/g) ?? []) {
    const marker = /^ {0,3}(`{3,}|~{3,})(.*?)(?:\r?\n)?$/.exec(line);
    if (!fence && marker && !(marker[1][0] === "`" && marker[2].includes("`"))) {
      fence = marker[1];
      parts.push(line);
    } else if (fence) {
      parts[parts.length - 1] += line;
      if (marker && marker[1][0] === fence[0] && marker[1].length >= fence.length && !marker[2].trim()) {
        fence = null;
        parts.push("");
      }
    } else {
      parts[parts.length - 1] += line;
    }
  }
  return parts.map((part, i) => i % 2 ? part : normalizeLocalBackslashLinks(part
    .replace(/<(video|audio)\b([^>]*)>([\s\S]*?)<\/\1>/gi, (original, kind: string, head: string, body: string) => {
      const source = attr(head, "src") ?? attr(body.match(/<source\b[^>]*>/i)?.[0] ?? "", "src");
      if (!source || !safeMediaUrl(source)) return original;
      const marker = source.includes("#") ? "&" : "#";
      return `\n\n[${kind}](<${source}${marker}jarvis-media=${kind}%2F${kind === "video" ? "mp4" : "mpeg"}>)\n\n`;
    })
    .replace(/<img\b[^>]*>/gi, original => {
      const src = attr(original, "src");
      if (!src || !safeMediaUrl(src)) return original;
      const alt = (attr(original, "alt") ?? "image").replace(/[\[\]\r\n]/g, " ");
      return `![${alt}](<${src}>)`;
    }))).join("");
}

const ImageKeysContext = createContext<ReadonlySet<string>>(new Set());
/** Per answer: the parent folder that tells a named file from a same-named one (fileRefs). */
const FileRefSuffixContext = createContext<ReadonlyMap<string, string>>(new Map());
/**
 * Where the text ends when it ends inside a fence, i.e. its last block is
 * still being written: a block that reaches this offset is that one. -1 when
 * every fence is closed.
 */
const OpenFenceContext = createContext(-1);

/** How long an open block must stand still before it is drawn as it is. */
const SETTLE_MS = 4000;

/**
 * A visual whose block is not closed yet. While its text keeps arriving its
 * place is held, so no half-written markup flickers by. A block that stands
 * still was never closed (the answer ended inside it) and is drawn as it is.
 */
function WhenSettled({ code, children }: { code: string; children: ReactNode }) {
  const [settled, setSettled] = useState<string | null>(null);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(code), SETTLE_MS);
    return () => window.clearTimeout(timer);
  }, [code]);
  return settled === code ? <>{children}</> : <Suspense fallback={null}><RenderedFencePending /></Suspense>;
}

/**
 * A fenced `chart` block as the chart it describes. While the block is still
 * arriving its place is held by a chart-shaped wait, so the reader never
 * watches JSON scroll by; a finished block that is not a drawable chart stays
 * the code it is.
 */
function ChartBlock({ code }: { code: string }) {
  const writing = useContext(OpenFenceContext) >= 0;
  const spec = useMemo(() => parseChartSpec(code), [code]);
  if (spec) return <Suspense fallback={null}><ChartFence spec={spec} /></Suspense>;
  if (writing) return <Suspense fallback={null}><ChartFencePending /></Suspense>;
  return <CodeBlock language="json" code={code} dense />;
}

// A file or folder address must not be loaded in this window: an empty href
// reloads the page, and a relative name is served back as the app itself.
function onChatLinkClick(event: { preventDefault(): void }, href: string, label = "", cwd = "") {
  const action = chatLinkAction(href, label);
  if (action.type === "allow") return;
  event.preventDefault();
  if (action.type === "local") void openLocalPath(action.path, cwd);
  else if (action.type === "external") void openExternalUrl(action.url);
}

/** A local link opens beside the conversation when a thread offers that, else on the computer. */
function openLocal(event: { preventDefault(): void }, href: string, label: string, openBeside: ((path: string, line?: number) => void) | null, cwd = "") {
  if (!openBeside) return onChatLinkClick(event, href, label, cwd);
  const action = chatLinkAction(href, label);
  if (action.type !== "local") return onChatLinkClick(event, href, label, cwd);
  event.preventDefault();
  const { path, line } = splitLocation(localPathFromChatHref(href) ?? action.path);
  if (line) openBeside(path, line);
  else openBeside(path);
}

/**
 * Whether a link's words are the file it links to (`[app.ts:42](src/app.ts#L42)`):
 * then it reads as a file reference. A link worded as prose stays a link.
 */
function namesItsTarget(words: string, target: string): boolean {
  const label = splitLocation(words);
  const destination = splitLocation(target);
  if (label.line !== undefined && label.line !== destination.line) return false;
  const named = fileRefKey(label.path).replace(/^\.\//, "");
  const linked = fileRefKey(destination.path).replace(/^\.\//, "");
  return Boolean(named) && (linked === named || linked.endsWith(`/${named}`));
}

/**
 * A picture, video or sound the answer links to on this computer, drawn by
 * the local-media route. Shown even where a transcript lists its pictures as
 * files: a linked file is the person asking to see it, not an answer's own
 * picture (#1528 lists those).
 */
function LocalMediaPreview({ path, cwd, label, kind }: { path: string; cwd: string; label: string; kind: "image" | "video" | "audio" }) {
  return <PictureDisplayContext.Provider value="shown">
    <MediaPreview src={localMediaUrl(path, cwd)} label={label} kind={kind} />
  </PictureDisplayContext.Provider>;
}

// Stable component identities are essential: changing these on each streamed
// token would unmount videos, reset playback and discard image error state.
const MARKDOWN_COMPONENTS: Components = {
  // A page an answer shows is a figure, and a figure cannot stand inside a paragraph.
  p: function ChatParagraph({ node, children, ...props }) {
    const page = node?.children.some(child => child.type === "element" && child.tagName === "img"
      && mediaKind(String(child.properties?.src ?? "")) === "page");
    return page ? <div {...props}>{children}</div> : <p {...props}>{children}</p>;
  },
  img: function ChatImage({ src = "", alt = "" }) {
    const t = useT();
    const openBeside = useContext(ChatPathOpener);
    const cwd = useContext(ChatLinkCwd);
    const local = localPathFromChatHref(src);
    if (local) {
      const file = splitLocation(local).path;
      const kind = localMediaKind(file);
      if (kind) return <LocalMediaPreview path={file} cwd={cwd} label={alt || file} kind={kind} />;
      return <a href={src} title={local} onClick={event => openLocal(event, src, alt || local, openBeside, cwd)}>{alt || local}</a>;
    }
    return <MediaPreview src={src} label={alt || t("chat_media.image_fallback")} kind={mediaKind(src) ?? "image"} />;
  },
  a: function MediaLink({ href = "", children }) {
    const imageKeys = useContext(ImageKeysContext);
    const openBeside = useContext(ChatPathOpener);
    const cwd = useContext(ChatLinkCwd);
    const kind = mediaKind(href);
    const label = Children.toArray(children).filter(child => typeof child === "string").join("") || kind || "media";
    if (kind && !imageKeys.has(assetKey(href))) return <MediaPreview src={href} label={label} kind={kind} />;
    // A coding agent the answer points at: its title and logo, opening its thread.
    const thread = threadRefFromChatHref(href);
    if (thread) {
      // The answer's own words stay: the link is part of its sentence.
      const written = Children.toArray(children).filter(child => typeof child === "string").join("");
      return <CodingAgentLink threadRef={thread} label={written} words={written} />;
    }
    // A page in the Artifacts section: its name with the page mark, opening it there.
    const page = pageRefFromChatHref(href);
    if (page) return <PageLink pageRef={page} label={Children.toArray(children).filter(child => typeof child === "string").join("")} />;
    const local = localPathFromChatHref(href);
    if (local) {
      const file = splitLocation(local).path;
      const media = localMediaKind(file);
      if (media) return <LocalMediaPreview path={file} cwd={cwd} label={label} kind={media} />;
    }
    // A web page: its site's logo and a short name; the full address is on the hover card.
    const web = local ? null : webLinkInfo(href, Children.toArray(children).every(child => typeof child === "string") ? label : null);
    if (web) return <WebLink info={web} onOpen={event => onChatLinkClick(event, href, label, cwd)}>{children}</WebLink>;
    const words = Children.toArray(children).every(child => typeof child === "string") ? label : "";
    if (local && openBeside && words && namesItsTarget(words, local)) {
      const fileRef = splitLocation(local);
      const open = () => (fileRef.line ? openBeside(fileRef.path, fileRef.line) : openBeside(fileRef.path));
      return <FileRefChip fileRef={fileRef} written={local} onOpen={open} />;
    }
    // An HTML file in a thread carries its path, so a right-click can offer its other view.
    const named = local && openBeside ? splitLocation(local).path : "";
    return <a href={href} title={local || undefined} data-html-page={isHtmlPath(named) ? named : undefined}
      onClick={event => openLocal(event, href, label, openBeside, cwd)}>{children}</a>;
  },
  // A file or folder the answer names in code (`todo.md`, `C:\…\clip.mp4`)
  // opens beside the conversation, where a thread offers that.
  code: function ChatCode({ node: _node, className, children, ...props }) {
    const openBeside = useContext(ChatPathOpener);
    const suffixes = useContext(FileRefSuffixContext);
    const text = Children.toArray(children).every(child => typeof child === "string") ? Children.toArray(children).join("") : "";
    const fileRef = openBeside && !className && text ? fileRefInCode(text) : null;
    if (!fileRef || !openBeside) return <code className={className} {...props}>{children}</code>;
    const open = () => (fileRef.line ? openBeside(fileRef.path, fileRef.line) : openBeside(fileRef.path));
    return <FileRefChip fileRef={fileRef} written={text.trim()} suffix={suffixes.get(fileRefKey(fileRef.path))} onOpen={open} />;
  },
  pre: function ChatPre({ children, node, ...props }) {
    const openFrom = useContext(OpenFenceContext);
    const fence = readFence(children);
    if (fence) {
      if (fence.language === CHART_FENCE) return <ChartBlock code={fence.code} />;
      if (fence.language === "json" || fence.language === "") {
        const result = parseToolResult(fence.code);
        if (result) return <ToolResultCard result={result} code={fence.code} />;
      }
      const language = visualFenceLanguage(fence.language, fence.code);
      if (language) {
        const drawn = <Suspense fallback={<pre>{children}</pre>}>
          {language === "mermaid" ? <MermaidFence code={fence.code} /> : <RenderedFence language={language} code={fence.code} />}
        </Suspense>;
        // The block the text ends in is still being written.
        const open = openFrom >= 0 && (node?.position?.end.offset ?? 0) >= openFrom;
        return open ? <WhenSettled code={fence.code}>{drawn}</WhenSettled> : drawn;
      }
      // Any other fenced code: its language on top, a copy button, highlighting.
      return <CodeBlock language={fence.language} code={fence.code} dense />;
    }
    return <pre {...props}>{children}</pre>;
  },
};

const REMARK_PLUGINS = [remarkGfm];
const chatMarkdownUrl = (url: string) => (url.startsWith("data:") ? safeMediaUrl(url) ?? "" : chatUrlTransform(url));

/**
 * Parsed once per text. A running turn redraws all of its rows on every event,
 * and re-parsing every finished paragraph each time held a long thread's
 * window at a full core until the desktop guard ended its renderer
 * (2026-12-09: the hung-page stacks sat in the markdown parser under
 * ThreadTurn). The link, code and media components read their own contexts,
 * so a held tree still follows a change there.
 */
export const ChatMarkdown = memo(function ChatMarkdown({ text, className }: { text: string; className?: string }) {
  const body = useMemo(() => normalizeMediaMarkup(text), [text]);
  // Only a thread draws file references, so only a thread needs their labels.
  const referencing = useContext(ChatPathOpener) !== null;
  const suffixes = useMemo(() => (referencing ? fileRefSuffixes(fileRefsInMarkdown(body)) : new Map<string, string>()), [referencing, body]);
  const imageKeys = useMemo(() => new Set(Array.from(body.matchAll(/!\[[^\]]*\]\(<?([^)>]+)>?\)/g), match => assetKey(match[1]))), [body]);
  const openFrom = useMemo(() => /```|~~~/.test(body) && endsInOpenFence(body) ? body.trimEnd().length : -1, [body]);
  const rendered = useMemo(() => <ReactMarkdown remarkPlugins={REMARK_PLUGINS} urlTransform={chatMarkdownUrl} components={MARKDOWN_COMPONENTS}>{body}</ReactMarkdown>, [body]);
  return <div className={cn("min-w-0 [overflow-wrap:anywhere]", className)}>
    <ImageKeysContext.Provider value={imageKeys}>
      <OpenFenceContext.Provider value={openFrom}>
        <FileRefSuffixContext.Provider value={suffixes}>
          {rendered}
        </FileRefSuffixContext.Provider>
      </OpenFenceContext.Provider>
    </ImageKeysContext.Provider>
  </div>;
});
