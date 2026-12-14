/**
 * Rich Markdown document renderer used across every `.md` viewing surface in
 * the app (IDE code editor preview, side-by-side preview, side-panel File tab,
 * and assistant character/instruction files).
 *
 * Brings together full GFM (tables, task lists, strikethrough, autolinks),
 * heading anchor navigation (`rehype-slug`), GitHub-style alerts (`[!NOTE]`,
 * `[!TIP]`, `[!IMPORTANT]`, `[!WARNING]`, `[!CAUTION]`), YAML front-matter
 * presentation, Shiki syntax-highlighted code blocks, Mermaid diagrams, charts,
 * inline SVG/HTML visual fences, ASCII tables, safe external link handling,
 * source-line annotations for side-by-side scroll sync, and double-click jump
 * to source line.
 */
import {
  Children,
  cloneElement,
  isValidElement,
  lazy,
  memo,
  Suspense,
  useEffect,
  useMemo,
  useRef,
  type HTMLAttributes,
  type MouseEvent,
  type ReactElement,
  type ReactNode,
} from "react";
import ReactMarkdown, { type Components, type ExtraProps } from "react-markdown";
import rehypeSlug from "rehype-slug";
import remarkGfm from "remark-gfm";
import { AlertTriangle, Info, Lightbulb, MessageSquareWarning, OctagonAlert, type LucideIcon } from "lucide-react";

import { isRemoteMedia, MarkdownPicture, safeMediaUrl } from "@/components/agentchat/MediaPreview";
import { CodeBlock } from "@/components/docs/CodeBlock";
import { AsciiTableFence } from "@/components/outputs/AsciiTableFence";
import { PROSE_BASE, splitFrontMatter } from "@/components/outputs/MarkdownProse";
import { RenderedFence } from "@/components/outputs/RenderedFence";
import { fenceLooseAsciiTables, parseAsciiTable } from "@/lib/asciiTable";
import { CHART_FENCE, parseChartSpec } from "@/lib/chartSpec";
import { openExternalUrl } from "@/lib/openExternal";
import { cn } from "@/lib/utils";
import { useT } from "@/i18n";
import { readFence, visualFenceLanguage } from "@/lib/visualFence";
import { scrollContainerToLine, subscribeSourceLine } from "./markdownScrollSync";

const ChartFence = lazy(() =>
  import("@/components/outputs/ChartFence").then((module) => ({ default: module.ChartFence })),
);
const MermaidFence = lazy(() =>
  import("@/components/outputs/MermaidFence").then((module) => ({ default: module.MermaidFence })),
);

const PLAIN_FENCE_LANGUAGES = new Set(["", "text", "txt", "plain", "plaintext", "ascii"]);

type AlertKind = "NOTE" | "TIP" | "IMPORTANT" | "WARNING" | "CAUTION";

const ALERT_META: Record<
  AlertKind,
  { icon: LucideIcon; frame: string; title: string }
> = {
  NOTE: {
    icon: Info,
    frame: "border-l-blue-500/80 bg-blue-500/[0.06] dark:bg-blue-400/[0.08]",
    title: "text-blue-600 dark:text-blue-400",
  },
  TIP: {
    icon: Lightbulb,
    frame: "border-l-emerald-500/80 bg-emerald-500/[0.06] dark:bg-emerald-400/[0.08]",
    title: "text-emerald-600 dark:text-emerald-400",
  },
  IMPORTANT: {
    icon: MessageSquareWarning,
    frame: "border-l-violet-500/80 bg-violet-500/[0.06] dark:bg-violet-400/[0.08]",
    title: "text-violet-600 dark:text-violet-400",
  },
  WARNING: {
    icon: AlertTriangle,
    frame: "border-l-amber-500/80 bg-amber-500/[0.06] dark:bg-amber-400/[0.08]",
    title: "text-amber-600 dark:text-amber-400",
  },
  CAUTION: {
    icon: OctagonAlert,
    frame: "border-l-rose-500/80 bg-rose-500/[0.06] dark:bg-rose-400/[0.08]",
    title: "text-rose-600 dark:text-rose-400",
  },
};

const ALERT_MARKER = /^\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*(?:\r?\n|$)/i;

/** Detect a GitHub/Markdown alert (`> [!NOTE]`) at the start of a blockquote. */
function extractAlert(children: ReactNode): { kind: AlertKind; body: ReactNode[] } | null {
  const items = Children.toArray(children).filter((child) => !(typeof child === "string" && !child.trim()));
  if (items.length === 0) return null;
  const first = items[0];
  if (!isValidElement<{ children?: ReactNode }>(first)) return null;

  const inline = Children.toArray(first.props.children);
  if (inline.length === 0 || typeof inline[0] !== "string") return null;
  const match = ALERT_MARKER.exec(inline[0]);
  if (!match) return null;

  const kind = match[1].toUpperCase() as AlertKind;
  const remainder = inline[0].slice(match[0].length);
  const nextInline = remainder ? [remainder, ...inline.slice(1)] : inline.slice(1);
  const rest = items.slice(1);
  const body: ReactNode[] =
    nextInline.length > 0
      ? [cloneElement(first as ReactElement<{ children?: ReactNode }>, { key: "alert-first" }, nextInline), ...rest]
      : rest;
  return { kind, body };
}

function sourceLineOf(node: ExtraProps["node"], offset: number): number | undefined {
  const start = node?.position?.start?.line;
  return typeof start === "number" ? start + offset : undefined;
}

const REMARK_PLUGINS = [remarkGfm];
const REHYPE_PLUGINS = [rehypeSlug];

export interface MarkdownDocumentProps {
  text: string;
  /** Resolve a relative image src into a displayable URL; null hides the image. */
  resolveImageUrl?: (src: string) => string | null;
  /** Handle clicking a relative workspace/file link (e.g. `./guide.md` or `../src/a.ts#L10`). */
  onOpenLink?: (href: string) => void;
  /** Called with the 1-based source line when the reader double-clicks a rendered block. */
  onJumpToLine?: (line: number) => void;
  /** Optional editor `fileKey` to track scroll position from a side-by-side source editor. */
  syncFileKey?: string;
  /** Tighter spacing for narrow panels such as the side-panel File tab. */
  compact?: boolean;
  className?: string;
  testId?: string;
}

export const MarkdownDocument = memo(function MarkdownDocument({
  text,
  resolveImageUrl,
  onOpenLink,
  onJumpToLine,
  syncFileKey,
  compact = false,
  className,
  testId = "markdown-document",
}: MarkdownDocumentProps) {
  const t = useT();
  const scrollRef = useRef<HTMLDivElement>(null);
  const resolveImageRef = useRef(resolveImageUrl);
  resolveImageRef.current = resolveImageUrl;
  const openLinkRef = useRef(onOpenLink);
  openLinkRef.current = onOpenLink;
  const jumpRef = useRef(onJumpToLine);
  jumpRef.current = onJumpToLine;

  const { meta, body, lineOffset } = useMemo(() => {
    const split = splitFrontMatter(text);
    const prefix = text.slice(0, text.length - split.body.length);
    const offset = prefix ? prefix.split(/\r?\n/).length - 1 : 0;
    return {
      meta: split.meta,
      body: fenceLooseAsciiTables(split.body),
      lineOffset: offset,
    };
  }, [text]);

  useEffect(() => {
    if (!syncFileKey) return;
    return subscribeSourceLine(syncFileKey, (line) => {
      const container = scrollRef.current;
      if (container) scrollContainerToLine(container, line);
    });
  }, [syncFileKey]);

  const components = useMemo<Components>(() => {
    const lineAttr = (node: ExtraProps["node"]) => {
      const line = sourceLineOf(node, lineOffset);
      return line !== undefined ? { "data-source-line": line } : {};
    };

    const heading =
      (Tag: "h1" | "h2" | "h3" | "h4" | "h5" | "h6", extraClass?: string) =>
      ({ node, className: headingClass, children, ...rest }: HTMLAttributes<HTMLHeadingElement> & ExtraProps) => (
        <Tag {...rest} {...lineAttr(node)} className={cn("scroll-mt-4", extraClass, headingClass)}>
          {children}
        </Tag>
      );

    return {
      h1: heading("h1", "border-b border-border/60 pb-2"),
      h2: heading("h2", "border-b border-border/50 pb-1.5"),
      h3: heading("h3"),
      h4: heading("h4"),
      h5: heading("h5"),
      h6: heading("h6"),
      p: ({ node, children, ...rest }) => (
        <p {...rest} {...lineAttr(node)}>
          {children}
        </p>
      ),
      ul: ({ node, className: listClass, children, ...rest }) => (
        <ul
          {...rest}
          {...lineAttr(node)}
          className={cn(listClass, listClass?.includes("contains-task-list") && "list-none pl-1")}
        >
          {children}
        </ul>
      ),
      ol: ({ node, children, ...rest }) => (
        <ol {...rest} {...lineAttr(node)}>
          {children}
        </ol>
      ),
      li: ({ node, className: itemClass, children, ...rest }) => (
        <li
          {...rest}
          {...lineAttr(node)}
          className={cn(itemClass, itemClass?.includes("task-list-item") && "list-none")}
        >
          {children}
        </li>
      ),
      hr: ({ node, ...rest }) => <hr {...rest} {...lineAttr(node)} />,
      input: ({ node: _node, type, checked, ...rest }) =>
        type === "checkbox" ? (
          <input
            type="checkbox"
            checked={Boolean(checked)}
            readOnly
            disabled
            aria-readonly="true"
            className="mr-2 h-3.5 w-3.5 translate-y-[2px] rounded border-border accent-primary align-baseline"
          />
        ) : (
          <input type={type} checked={checked} {...rest} />
        ),
      pre: ({ node, children }) => {
        const fence = readFence(children);
        if (fence === null) {
          return <pre {...lineAttr(node)}>{children}</pre>;
        }
        const { language, code } = fence;
        const wrap = (content: ReactNode) => (
          <div {...lineAttr(node)} className="not-prose my-3">
            {content}
          </div>
        );
        if (language === CHART_FENCE) {
          const spec = parseChartSpec(code);
          if (spec) {
            return wrap(
              <Suspense fallback={null}>
                <ChartFence spec={spec} />
              </Suspense>,
            );
          }
        }
        const visualLanguage = visualFenceLanguage(language, code);
        if (visualLanguage) {
          if (visualLanguage === "mermaid") {
            return wrap(
              <Suspense fallback={<CodeBlock language={language} code={code} dense={compact} />}>
                <MermaidFence code={code} />
              </Suspense>,
            );
          }
          return wrap(<RenderedFence language={visualLanguage} code={code} />);
        }
        if (PLAIN_FENCE_LANGUAGES.has(language)) {
          const grid = parseAsciiTable(code);
          if (grid !== null) return wrap(<AsciiTableFence grid={grid} code={code} />);
        }
        return wrap(<CodeBlock language={language} code={code} dense={compact} />);
      },
      code: ({ node: _node, className: codeClass, children, ...rest }) => (
        <code className={codeClass} {...rest}>
          {children}
        </code>
      ),
      table: ({ node, children }) => (
        <div {...lineAttr(node)} className="not-prose my-4 overflow-x-auto rounded-md border border-border">
          <table className="w-full text-sm [&_td]:px-3 [&_td]:py-1.5 [&_th]:px-3 [&_th]:py-2 [&_th]:text-left [&_th]:font-semibold [&_thead]:bg-muted/40 [&_tr]:border-t [&_tr]:border-border/60 [&_thead_tr]:border-t-0">
            {children}
          </table>
        </div>
      ),
      blockquote: ({ node, children }) => {
        const alert = extractAlert(children);
        if (alert) {
          const meta = ALERT_META[alert.kind];
          const Icon = meta.icon;
          return (
            <div
              {...lineAttr(node)}
              data-md-alert={alert.kind.toLowerCase()}
              className={cn("my-4 rounded-r-md border-l-[3px] px-4 py-2.5 text-sm", meta.frame)}
            >
              <p className={cn("not-prose mb-1 flex items-center gap-1.5 text-xs font-semibold tracking-wide", meta.title)}>
                <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden />
                {t(`code_editor.markdown_alert.${alert.kind.toLowerCase()}`)}
              </p>
              <div className="[&>*:first-child]:mt-0 [&>*:last-child]:mb-0">{alert.body}</div>
            </div>
          );
        }
        return (
          <blockquote
            {...lineAttr(node)}
            className="border-l-2 border-primary/50 pl-4 not-italic text-muted-foreground"
          >
            {children}
          </blockquote>
        );
      },
      a: ({ node: _node, href = "", children, ...rest }) => {
        if (/^(https?:|mailto:)/i.test(href)) {
          return (
            <a
              href={href}
              rel="noopener noreferrer"
              onClick={(event) => {
                event.preventDefault();
                void openExternalUrl(href);
              }}
              {...rest}
            >
              {children}
            </a>
          );
        }
        if (href.startsWith("#")) {
          return (
            <a
              href={href}
              onClick={(event) => {
                event.preventDefault();
                const container = scrollRef.current;
                const raw = href.slice(1);
                if (!container || !raw) return;
                let id = raw;
                try {
                  id = decodeURIComponent(raw);
                } catch {
                  // Keep the raw fragment when percent-decoding fails.
                }
                const target = Array.from(container.querySelectorAll<HTMLElement>("[id]")).find(
                  (el) => el.id === id || el.id.toLowerCase() === id.toLowerCase(),
                );
                target?.scrollIntoView({ behavior: "smooth", block: "start" });
              }}
              {...rest}
            >
              {children}
            </a>
          );
        }
        return (
          <a
            href={href}
            onClick={(event) => {
              event.preventDefault();
              openLinkRef.current?.(href);
            }}
            {...rest}
          >
            {children}
          </a>
        );
      },
      img: ({ node: _node, src = "", alt, ...rest }) => {
        if (!src) return null;
        if (src.startsWith("data:")) {
          const safe = safeMediaUrl(src);
          return safe ? <img src={safe} alt={alt ?? ""} loading="lazy" {...rest} /> : null;
        }
        if (isRemoteMedia(src) || src.startsWith("//") || /^[a-z][a-z0-9+.-]*:/i.test(src)) {
          return <MarkdownPicture src={src} alt={alt} />;
        }
        const resolved = resolveImageRef.current?.(src) ?? null;
        if (!resolved) {
          return <span className="text-xs text-muted-foreground">[{alt || src}]</span>;
        }
        return <img src={resolved} alt={alt ?? ""} loading="lazy" {...rest} />;
      },
    };
  }, [compact, lineOffset, t]);

  const handleDoubleClick = (event: MouseEvent<HTMLElement>) => {
    const jump = jumpRef.current;
    if (!jump) return;
    const target = event.target instanceof HTMLElement ? event.target : null;
    const block = target?.closest<HTMLElement>("[data-source-line]");
    const line = block ? Number(block.dataset.sourceLine) : NaN;
    if (Number.isFinite(line) && line > 0) jump(line);
  };

  return (
    <div ref={scrollRef} className={cn("scrollbar-jarvis h-full overflow-auto", className)}>
      <article
        data-testid={testId}
        onDoubleClick={handleDoubleClick}
        className={cn(
          PROSE_BASE,
          "mx-auto text-sm leading-relaxed",
          compact ? "max-w-none px-4 py-4 prose-sm" : "max-w-4xl px-8 py-6",
        )}
      >
        {meta !== null && (
          <div data-testid="markdown-front-matter" className="not-prose mb-5">
            <CodeBlock language="yaml" code={meta} dense={compact} />
          </div>
        )}
        <ReactMarkdown remarkPlugins={REMARK_PLUGINS} rehypePlugins={REHYPE_PLUGINS} components={components}>
          {body}
        </ReactMarkdown>
      </article>
    </div>
  );
});
