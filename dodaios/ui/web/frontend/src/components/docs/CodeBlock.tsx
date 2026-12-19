import { Fragment, memo, useEffect, useRef, useState } from "react";
import { Check, Copy } from "lucide-react";
import type { BundledLanguage, ShikiTransformer } from "shiki";

import { robustCopy } from "@/lib/clipboard";
import { cn } from "@/lib/utils";
import { useT } from "@/i18n";

/**
 * Shiki-based code block with copy button and language tag.
 *
 * Shiki is ESM-only and large, so grammars are lazy-loaded only when a guide
 * or chat message actually contains that language. One singleton highlighter
 * (and one Oniguruma WASM instance) is shared across ALL languages via
 * `loadLanguage`, instead of spawning a separate WASM runtime per language.
 * Opening ordinary prose docs never downloads Shiki.
 *
 * If the language isn't recognized, fall back to ``txt`` without highlighting.
 */
type ShikiHighlighterApi = {
  codeToTokens: (code: string, opts: { lang: BundledLanguage; theme: typeof CODE_THEMES[keyof typeof CODE_THEMES] }) =>
    { tokens: { content: string; color?: string }[][] };
  codeToHtml: (
    code: string,
    opts: {
      lang: string;
      themes: { light: string; dark: string };
      defaultColor: string;
      transformers?: ShikiTransformer[];
    },
  ) => string;
  loadLanguage?: (...langs: BundledLanguage[]) => Promise<void>;
  getLoadedLanguages?: () => string[];
};

/**
 * Both themes are baked into ONE highlight pass.
 *
 * Shiki's dual-theme mode writes the light colour into `color:` and the dark
 * one into a `--shiki-dark` custom property on the same span; the rule in
 * index.css picks whichever the app is currently in. That means switching the
 * theme costs nothing — no re-highlight, no second Shiki download, no flash of
 * unstyled code — which matters because these blocks appear inside long guides
 * where re-rendering would jump the scroll position.
 */
const CODE_THEMES = { light: "github-light", dark: "github-dark-default" } as const;

let singletonHighlighterPromise: Promise<ShikiHighlighterApi> | null = null;
const loadedLanguages = new Set<string>();
const inFlightLanguages = new Map<string, Promise<void>>();
const HIGHLIGHT_CACHE_LIMIT = 300;
const highlightCache = new Map<string, string>();

const CANONICAL_LANGS: Record<string, BundledLanguage> = {
  bash: "bash",
  shell: "bash",
  sh: "bash",
  powershell: "powershell",
  ps1: "powershell",
  python: "python",
  py: "python",
  typescript: "typescript",
  ts: "typescript",
  tsx: "tsx",
  javascript: "javascript",
  js: "javascript",
  jsx: "jsx",
  json: "json",
  yaml: "yaml",
  yml: "yaml",
  toml: "toml",
  ini: "ini",
  xml: "xml",
  html: "html",
  css: "css",
  rust: "rust",
  go: "go",
  java: "java",
  c: "c",
  cpp: "cpp",
  csharp: "csharp",
  kotlin: "kotlin",
  swift: "swift",
  sql: "sql",
  diff: "diff",
  markdown: "markdown",
  md: "markdown",
};

function resolveLang(language: string): BundledLanguage | "txt" {
  return CANONICAL_LANGS[language] ?? "txt";
}

function highlightCacheKey(lang: string, code: string, markLine?: number): string {
  return `${lang}\0${markLine ?? 0}\0${code}`;
}

function readCachedHighlight(language: string, code: string, markLine?: number): string | null {
  const lang = resolveLang(language);
  if (lang === "txt") return null;
  const key = highlightCacheKey(lang, code, markLine);
  const hit = highlightCache.get(key);
  if (hit === undefined) return null;
  // Refresh LRU order so revisited threads stay warm.
  highlightCache.delete(key);
  highlightCache.set(key, hit);
  return hit;
}

function writeCachedHighlight(key: string, html: string): void {
  highlightCache.delete(key);
  highlightCache.set(key, html);
  while (highlightCache.size > HIGHLIGHT_CACHE_LIMIT) {
    const oldest = highlightCache.keys().next().value;
    if (oldest === undefined) break;
    highlightCache.delete(oldest);
  }
}

/** Share the docs highlighter with read-only code review, without parsing HTML. */
export async function reviewTokens(code: string, language: string, dark: boolean) {
  const lang = resolveLang(language);
  if (lang === "txt") return undefined;
  const highlighter = await loadHighlighter(lang);
  return highlighter.codeToTokens(code, { lang, theme: dark ? CODE_THEMES.dark : CODE_THEMES.light }).tokens;
}

async function loadHighlighter(language: BundledLanguage): Promise<ShikiHighlighterApi> {
  if (!singletonHighlighterPromise) {
    const initialLang = language;
    const created = import("shiki")
      .then(async (shiki) => {
        const highlighter = await shiki.createHighlighter({
          themes: [CODE_THEMES.light, CODE_THEMES.dark],
          langs: [initialLang],
        });
        loadedLanguages.add(initialLang);
        return highlighter;
      })
      .catch((error) => {
        if (singletonHighlighterPromise === created) {
          singletonHighlighterPromise = null;
          loadedLanguages.clear();
          inFlightLanguages.clear();
        }
        throw error;
      });
    singletonHighlighterPromise = created;
  }

  const highlighter = await singletonHighlighterPromise;
  if (!loadedLanguages.has(language)) {
    if (highlighter.getLoadedLanguages?.().includes(language)) {
      loadedLanguages.add(language);
    } else if (typeof highlighter.loadLanguage === "function") {
      let pending = inFlightLanguages.get(language);
      if (!pending) {
        const load = highlighter.loadLanguage(language);
        pending = load.then(() => {
          loadedLanguages.add(language);
        });
        inFlightLanguages.set(language, pending);
        void pending.finally(() => {
          if (inFlightLanguages.get(language) === pending) {
            inFlightLanguages.delete(language);
          }
        });
      }
      await pending;
    } else {
      // Lightweight test mocks that only stub `codeToHtml` need no extra grammar load.
      loadedLanguages.add(language);
    }
  }

  return highlighter;
}

/** Test-only reset for the shared Shiki singleton and HTML cache. */
export function resetCodeBlockHighlighterForTests(): void {
  singletonHighlighterPromise = null;
  loadedLanguages.clear();
  inFlightLanguages.clear();
  highlightCache.clear();
}

interface CodeBlockProps {
  language: string;
  code: string;
  /**
   * Draw the block's own frame — border, language tag, copy button. Off when
   * the caller frames the code itself (a rendered fence's Source view), so two
   * header bars never stack.
   */
  chrome?: boolean;
  /** Less air around the frame: a chat answer, not a long guide. */
  dense?: boolean;
  /** A line (1-based) to mark and bring into view: the one a file reference pointed at. */
  markLine?: number;
}

/** The class the marked line wears; styled in index.css, since Shiki writes it at runtime. */
const MARKED_LINE = "code-line-marked";

export const CodeBlock = memo(function CodeBlock({ language, code, chrome = true, dense = false, markLine }: CodeBlockProps) {
  const t = useT();
  const [html, setHtml] = useState<string | null>(() => readCachedHighlight(language, code, markLine));
  const [copied, setCopied] = useState(false);
  const mountedRef = useRef(true);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    const lang = resolveLang(language);
    if (lang === "txt") {
      setHtml(null);
      return;
    }
    const key = highlightCacheKey(lang, code, markLine);
    const cached = readCachedHighlight(language, code, markLine);
    if (cached !== null) {
      setHtml(cached);
      return;
    }
    void loadHighlighter(lang)
      .then((highlighter) => {
        if (cancelled || !mountedRef.current) return;
        try {
          const out = highlighter.codeToHtml(code, {
            lang,
            themes: CODE_THEMES,
            defaultColor: "light",
            transformers: markLine ? [{
              line(node, line) {
                if (line === markLine) this.addClassToHast(node, MARKED_LINE);
              },
            }] : [],
          });
          writeCachedHighlight(key, out);
          setHtml(out);
        } catch {
          setHtml(null);
        }
      })
      .catch(() => {
        if (!cancelled && mountedRef.current) setHtml(null);
      });
    return () => {
      cancelled = true;
    };
  }, [language, code, markLine]);

  // The marked line comes into view once it is drawn, and again when the
  // highlighted version replaces the plain one.
  useEffect(() => {
    if (!markLine) return;
    rootRef.current?.querySelector(`.${MARKED_LINE}`)?.scrollIntoView?.({ block: "center" });
  }, [markLine, code, html]);

  const handleCopy = () => {
    void robustCopy(code).then((copied) => {
      if (!copied) return;
      setCopied(true);
      window.setTimeout(() => {
        if (mountedRef.current) setCopied(false);
      }, 1500);
    });
  };

  return (
    <div
      ref={rootRef}
      className={cn(
        "not-prose group relative overflow-hidden",
        chrome && "rounded-lg border border-border bg-card",
        chrome && (dense ? "my-3" : "my-6"),
      )}
    >
      {chrome && (
        <div className="flex h-9 items-center justify-between border-b border-border pl-4 pr-1.5">
          <span className="font-mono text-xs text-muted-foreground">
            {language || "text"}
          </span>
          <button
            type="button"
            onClick={handleCopy}
            className={cn(
              "inline-flex h-7 items-center gap-1.5 rounded-sm px-2 text-xs font-medium text-muted-foreground transition-colors",
              "hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            )}
            title={t("docs_content.copy_code")}
            aria-label={
              copied ? t("docs_content.code_copied") : t("docs_content.copy_code")
            }
          >
            {copied ? (
              <Check className="h-3.5 w-3.5 text-success" aria-hidden="true" />
            ) : (
              <Copy className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            <span aria-hidden="true">
              {copied ? t("docs_content.code_copied") : t("docs_content.copy")}
            </span>
            <span className="sr-only" aria-live="polite">
              {copied ? t("docs_content.code_copied") : ""}
            </span>
          </button>
        </div>
      )}
      {/* Body — either Shiki HTML or plain text */}
      {html ? (
        <div
          className="code-block-body overflow-x-auto px-4 py-3.5 font-mono text-sm leading-6 [&_pre]:m-0 [&_pre]:!bg-transparent [&_pre]:font-mono"
          // sanitized by Shiki — our code is only rendered locally
          dangerouslySetInnerHTML={{ __html: html }}
        />
      ) : (
        <pre className="m-0 overflow-x-auto px-4 py-3.5 font-mono text-sm leading-6 text-foreground">
          <code>
            {markLine
              // Line by line only when one is marked; otherwise one text node.
              ? code.split("\n").map((text, index) => <Fragment key={index}>
                {index > 0 && "\n"}
                <span className={cn("line", index + 1 === markLine && MARKED_LINE)}>{text}</span>
              </Fragment>)
              : code}
          </code>
        </pre>
      )}
    </div>
  );
});
