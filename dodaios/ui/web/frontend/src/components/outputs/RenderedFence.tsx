/**
 * A visual an answer carries, DRAWN the way the reader expects a picture to
 * appear: a fenced `html` / `svg` block, a diagram, or a self-contained page
 * an agent linked. Shown as a code block, the "picture" is a wall of angle
 * brackets. Here it draws as a figure that takes the height of what is in it,
 * with its source, a copy button and a full view one click away.
 *
 * Safety is the artifact page's model, mirrored for inline markup:
 * - Every visual renders in an `<iframe srcdoc>` whose sandbox never has
 *   `allow-same-origin`, so it lives in an opaque origin that cannot reach the
 *   app's cookies, storage or API.
 * - A Content-Security-Policy is the first thing in the document. It blocks
 *   every subresource fetch (`INLINE_HTML_CSP`, the verbatim twin of
 *   `ARTIFACT_PAGE_CSP` in `dodaios/ui/web/artifact_view.py`).
 * - The visual's OWN scripts do not run by default. The policy then allows
 *   one script only, by a nonce made for this frame: the size reporter the
 *   frame is given, so the figure can take its content's height. Markup
 *   written before the nonce existed cannot carry it, and the policy stands
 *   in front of all of it, so nothing the author wrote runs: no script tag,
 *   no handler attribute, no `javascript:` address. A refresh and a `<link>`
 *   need no script, so they are taken out (`lib/stillPage.ts`).
 * - The visual's scripts run only after an explicit "Run scripts" click.
 *   The app's own policy keeps the frame from going to a web address, but no
 *   policy stops a script from looking up a host name or opening a WebRTC
 *   connection; that is why running is the reader's choice, never the default
 *   (issue #346).
 * - The parent trusts a size message only from that frame's own window, with
 *   that frame's token, and only up to a ceiling.
 */
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { Check, Code2, Copy, Eye, Globe, Loader2, Maximize2, Play, RefreshCw, ShieldAlert, ShieldCheck, ShieldX, X } from "lucide-react";

import { robustCopy } from "@/lib/clipboard";
import { withoutWaysOut } from "@/lib/stillPage";
import { cn } from "@/lib/utils";
import { useT } from "@/i18n";
import { FRAMED_LINK_MESSAGE, useFramedPageLinks } from "@/hooks/useFramedPageLinks";
import { useThemeValue, type Theme } from "@/hooks/useTheme";
import { useIdeBrowserLinkStore } from "@/components/agentic/sidePanel/browser/ideBrowserLinks";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { CodeBlock } from "@/components/docs/CodeBlock";

export type FenceLanguage = "html" | "svg";

/** Twin of `ARTIFACT_PAGE_CSP` (dodaios/ui/web/artifact_view.py) — keep in step. */
export const INLINE_HTML_CSP =
  "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; " +
  "img-src data: blob:; font-src data:; media-src data: blob:; connect-src 'none'; " +
  "form-action 'none'; frame-src 'none'; base-uri 'none';";

/** The message type the size reporter posts with the document's height. */
export const INLINE_HTML_SIZE_MESSAGE = "jarvis-inline-html-size";

const MIN_FRAME_PX = 40;
/** A taller visual scrolls inside its figure; the full view shows all of it. */
const MAX_FRAME_PX = 640;
/** The figure's height until its frame reports the real one. */
const START_FRAME_PX = 160;

/**
 * The colours a visual can name instead of fixing its own: `var(--fg)` and
 * so on. The agents are told these names (`dodaios/agent_chat/thread_visuals.py`,
 * pinned by a parity test), so a drawing made with them reads in both palettes.
 */
export const VISUAL_TOKENS = ["fg", "muted", "line", "surface", "accent", "ok", "warn", "bad"] as const;
type Token = (typeof VISUAL_TOKENS)[number];
export type VisualSkin = Record<Token, string>;

/** A drawing that fixes its own colours expects a white page: it gets one, in both palettes. */
const PAPER: VisualSkin = {
  fg: "#171717", muted: "#545454", line: "#c4c4c4", surface: "#f5f5f5",
  accent: "#096cdc", ok: "#15803d", warn: "#a95c04", bad: "#c52020",
};
const DARK: VisualSkin = {
  fg: "#fafafa", muted: "#ababab", line: "#4d4d4d", surface: "#1f1f1f",
  accent: "#3d8bff", ok: "#22c35e", warn: "#f59e0b", bad: "#df3a3a",
};
/** Where each token comes from in the app's own palette. */
const APP_TOKENS: Record<Token, string> = {
  fg: "--foreground", muted: "--muted-foreground", line: "--border-strong", surface: "--secondary",
  accent: "--accent", ok: "--success", warn: "--warning", bad: "--destructive",
};

/**
 * The app's palette as the visual's colours, read from the page so a design
 * the person made carries into the drawing. Where the page cannot say
 * (a test, a missing token) the built-in palette of that theme stands in.
 */
export function appSkin(theme: Theme): VisualSkin {
  const fallback = theme === "dark" ? DARK : PAPER;
  if (typeof document === "undefined" || !document.body) return fallback;
  const probe = document.createElement("span");
  probe.style.display = "none";
  document.body.appendChild(probe);
  const skin = { ...fallback };
  try {
    for (const token of VISUAL_TOKENS) {
      probe.style.color = "";
      probe.style.color = `hsl(var(${APP_TOKENS[token]}))`;
      const colour = getComputedStyle(probe).color;
      if (/^rgba?\(\s*\d/.test(colour)) skin[token] = colour;
    }
  } finally {
    probe.remove();
  }
  return skin;
}

/** The colour of the surface a themed visual stands on (the figure's own), for what must cover a line behind it. */
export function appSurface(theme: Theme): string {
  const fallback = theme === "dark" ? "#171717" : "#ffffff";
  if (typeof document === "undefined" || !document.body) return fallback;
  const probe = document.createElement("span");
  probe.style.display = "none";
  probe.style.color = "hsl(var(--card))";
  document.body.appendChild(probe);
  try {
    const colour = getComputedStyle(probe).color;
    return /^rgba?\(\s*\d/.test(colour) ? colour : fallback;
  } finally {
    probe.remove();
  }
}

const TOKEN_NAMES = VISUAL_TOKENS.join("|");
const USES_TOKEN = new RegExp(`var\\(\\s*--(?:${TOKEN_NAMES})\\b`, "i");
/** A visual that sets `--fg` itself means its own colour by that name, not the chat's. */
const DEFINES_TOKEN = new RegExp(`--(?:${TOKEN_NAMES})\\s*:`, "i");
const OWN_PALETTES = /data-theme|prefers-color-scheme|light-dark\(/i;

/**
 * Whether a visual follows the palette it is shown in: it names the chat's
 * colours, or brings a light and a dark look of its own. Such a visual draws
 * straight on the app's surface; any other one draws on a white page.
 */
export function isThemeAware(code: string): boolean {
  return OWN_PALETTES.test(code) || (USES_TOKEN.test(code) && !DEFINES_TOKEN.test(code));
}

/** The words in a visual's `<title>`, when it has one: the figure's caption. */
export function visualTitle(code: string): string {
  const match = /<title[^>]*>([^<]{1,160})<\/title>/i.exec(code);
  return match ? match[1].replace(/\s+/g, " ").trim() : "";
}

/** Whether a page has anything that would run: a script or a handler attribute. */
export function hasScripts(code: string): boolean {
  return /<script[\s>]/i.test(code) || /<[a-z][^>]*\son[a-z]+\s*=/i.test(code);
}

/** An SVG that gives a size and no view box cannot scale down; its size becomes its view box. */
export function scalableSvg(svg: string): string {
  return svg.replace(/<svg(?=[\s>])[^>]*>/i, (root) => {
    if (/\sviewBox\s*=/i.test(root)) return root;
    const size = (name: string) => new RegExp(`\\s${name}\\s*=\\s*["']?\\s*([0-9.]+)(?:px)?\\s*["']?[\\s>/]`, "i").exec(root)?.[1];
    const width = size("width");
    const height = size("height");
    return width && height ? root.replace(/^<svg/i, `<svg viewBox="0 0 ${width} ${height}"`) : root;
  });
}

/**
 * A visual that asks which palette the reader prefers gets the app's answer.
 *
 * What `prefers-color-scheme` says inside a frame depends on the engine and on
 * the computer's own appearance, and neither has to agree with the palette the
 * app is in. A page that turned dark for the computer while the app is light
 * would be light text on a light surface. So each such query is replaced by
 * one that is simply true or false for the look the visual is drawn in.
 */
export function pinColourScheme(code: string, look: Theme): string {
  return code.replace(/\(\s*prefers-color-scheme\s*:\s*(dark|light)\s*\)/gi, (_query, asked: string) =>
    asked.toLowerCase() === look ? "(min-width:0px)" : "(max-width:0px)");
}

/** A value no page written beforehand can know. */
function makeNonce(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

function reporterScript(token: string): string {
  const safe = token.replace(/[^\w:-]/g, "");
  return (
    "(function(){function h(){var d=document.documentElement,b=document.body;" +
    "return Math.ceil(Math.max(d.offsetHeight,b?b.scrollHeight:0,b?b.offsetHeight:0))}" +
    `function r(){try{parent.postMessage({type:"${INLINE_HTML_SIZE_MESSAGE}",token:"${safe}",` +
    'height:h()},"*")}catch(e){}}' +
    "try{new ResizeObserver(r).observe(document.documentElement)}catch(e){}" +
    'addEventListener("DOMContentLoaded",r);addEventListener("load",r);r();' +
    // The frame goes to no other address and opens no window, so there a link does
    // nothing itself: the app opens a web link the reader clicks. PAGE_LINKS_SCRIPT
    // (dodaios/ui/web/artifact_view.py) finds and holds the link the same way, and it too
    // keeps the browser from opening a tab of its own for a click with Ctrl or Shift.
    'addEventListener("click",function(e){var b=document.baseURI,u,t,no,w=e.ctrlKey||e.metaKey||e.shiftKey,' +
    'a=e.composedPath().find(function(n){return n.matches&&n.matches("a,area")});' +
    'try{u=a&&new URL(a.getAttribute("href")||a.getAttributeNS("http://www.w3.org/1999/xlink","href")||"",b)}catch(x){}' +
    'if(!u||u.protocol==="javascript:"||u.host===new URL(b).host)return;' +
    "if(w){e.preventDefault();e.preventDefault=function(){no=1}}" +
    't=a.getAttribute("target");a.setAttribute("target","_blank");setTimeout(function(){' +
    't===null?a.removeAttribute("target"):a.setAttribute("target",t);' +
    `if(/^https?:$/.test(u.protocol)&&!(w?no:e.defaultPrevented))parent.postMessage({type:"${FRAMED_LINK_MESSAGE}",href:u.href},"*")})},true)})();`
  );
}

export interface VisualDocumentOptions {
  language?: FenceLanguage;
  /** The app's palette right now. */
  theme: Theme;
  /** Names this frame's size messages. */
  token: string;
  /** Allows the size reporter while the visual's own scripts are off. */
  nonce: string;
  /** The reader asked for the visual's own scripts. */
  scripts?: boolean;
  /** Draws on the app's surface in its colours; left out, the visual says so itself (`isThemeAware`). */
  themed?: boolean;
  skin?: VisualSkin;
  /** The full view: a drawing stands in the middle of the room it is given. */
  fill?: boolean;
}

/**
 * The document the frame loads. The policy, the colours and the size reporter
 * come first, in front of everything the author wrote; a whole page follows
 * as it is, a fragment or a bare `<svg>` is set in a minimal page. Exported
 * for the tests.
 */
export function visualDocument(code: string, options: VisualDocumentOptions): string {
  const doc = composeDocument(code, options);
  return options.scripts ? doc : withoutWaysOut(doc);
}

function composeDocument(code: string, options: VisualDocumentOptions): string {
  const { language = "html", theme, token, nonce, scripts = false } = options;
  const themed = options.themed ?? isThemeAware(code);
  const look: Theme = themed ? theme : "light";
  const skin = options.skin ?? (themed ? appSkin(theme) : PAPER);
  const policy = scripts ? INLINE_HTML_CSP : INLINE_HTML_CSP.replace("script-src 'unsafe-inline'", `script-src 'nonce-${nonce}'`);
  const colours = VISUAL_TOKENS.map((name) => `--${name}:${skin[name]}`).join(";");
  const head =
    '<meta charset="utf-8">' +
    `<meta http-equiv="Content-Security-Policy" content="${policy}">` +
    // The scheme is fixed here, so `light-dark()` and a page's own `color-scheme: light dark` follow the look too.
    `<style>:root{${colours};color-scheme:${look} !important}</style>` +
    `<script nonce="${nonce}">${reporterScript(token)}</script>`;
  if (language === "html" && /<html[\s>]/i.test(code)) {
    // The page's own doctype would come too late to count; ours already stands.
    let page = pinColourScheme(code, look).replace(/^\s*<!doctype[^>]*>/i, "");
    if (!/<html[^>]*\sdata-theme=/i.test(page)) {
      page = page.replace(/<html(\s[^>]*)?>/i, (_match, attrs: string | undefined) => `<html${attrs ?? ""} data-theme="${look}">`);
    }
    return `<!doctype html>${head}${page}`;
  }
  const body = pinColourScheme(language === "svg" ? scalableSvg(code) : code, look);
  return (
    `<!doctype html><html lang="en" data-theme="${look}"><head>${head}<style>` +
    "html,body{margin:0}" +
    `body{padding:${language === "svg" ? "12px" : "16px"};color:var(--fg);` +
    'font:14px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif;overflow-wrap:anywhere}' +
    "body>:first-child{margin-top:0}body>:last-child{margin-bottom:0}" +
    "svg,img,canvas,video{max-width:100%;height:auto}" +
    (language === "svg" ? "body>svg{display:block;margin:0 auto}" : "") +
    (language === "svg" && options.fill
      ? "html{height:100%}body{box-sizing:border-box;min-height:100%;display:flex;align-items:center;justify-content:center}body>svg{margin:0}"
      : "") +
    `</style></head><body>${body}</body></html>`
  );
}

/**
 * The sandboxed frame a visual renders in. It takes the height its content
 * reports; `fill` (the full view) takes the height it is given instead.
 */
export function InlineHtmlFrame({
  html,
  title,
  language = "html",
  scripts = false,
  themed,
  fill = false,
}: {
  html: string;
  title: string;
  language?: FenceLanguage;
  scripts?: boolean;
  themed?: boolean;
  fill?: boolean;
}) {
  const theme = useThemeValue();
  const token = useId().replace(/[^\w:-]/g, "");
  const [nonce] = useState(makeNonce);
  const ref = useRef<HTMLIFrameElement>(null);
  useFramedPageLinks(ref);
  const [height, setHeight] = useState(START_FRAME_PX);
  const onSurface = themed ?? isThemeAware(html);

  useEffect(() => {
    if (fill) return;
    const onMessage = (event: MessageEvent) => {
      const frame = ref.current;
      if (!frame || event.source !== frame.contentWindow) return;
      const data: unknown = event.data;
      if (
        typeof data !== "object" ||
        data === null ||
        (data as { type?: unknown }).type !== INLINE_HTML_SIZE_MESSAGE ||
        (data as { token?: unknown }).token !== token
      ) {
        return;
      }
      const reported = Number((data as { height?: unknown }).height);
      if (!Number.isFinite(reported)) return;
      setHeight(Math.min(MAX_FRAME_PX, Math.max(MIN_FRAME_PX, Math.ceil(reported))));
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [token, fill]);

  const doc = useMemo(
    () => visualDocument(html, { language, theme, token, nonce, scripts, themed: onSurface, fill }),
    [html, language, theme, token, nonce, scripts, onSurface, fill],
  );

  return (
    <iframe
      ref={ref}
      key={`${theme}-${scripts ? "scripts" : "inert"}`}
      title={title}
      srcDoc={doc}
      // Never `allow-same-origin`: the frame stays in an opaque origin.
      sandbox="allow-scripts"
      referrerPolicy="no-referrer"
      style={{ height: fill ? "100%" : height, background: onSurface ? "transparent" : "#fff" }}
      data-scripts={scripts ? "on" : "off"}
      data-look={onSurface ? "themed" : "paper"}
      className="block w-full border-0"
      data-testid="inline-html-frame"
    />
  );
}

const FIGURE = "not-prose group/visual relative isolate my-4 overflow-hidden rounded-xl border border-border bg-card";
const TOOL = "flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

/** A visual's place while its block is still being written, so no half-drawn markup flickers by. */
export function RenderedFencePending() {
  const t = useT();
  return (
    <figure className={FIGURE} data-testid="rendered-fence-pending" role="status" aria-label={t("outputs_view.visual_pending")}>
      <div className="flex h-40 flex-col justify-center gap-3 px-6">
        <div className="h-3 w-2/5 animate-pulse rounded-full bg-foreground/10 motion-reduce:animate-none" />
        <div className="h-16 animate-pulse rounded-lg bg-foreground/[0.07] motion-reduce:animate-none" />
        <div className="h-3 w-3/5 animate-pulse rounded-full bg-foreground/10 motion-reduce:animate-none" />
      </div>
      <figcaption className="border-t border-border px-3 py-2 text-xs text-muted-foreground">{t("outputs_view.visual_pending")}</figcaption>
    </figure>
  );
}

export interface VisualVerifyResult {
  ok: boolean;
  warnings: string[];
  issues: string[];
}

const VISUAL_VERIFY_URL = "/api/agentic-ide/control-plane/verify-visual";
const VISUAL_VERIFY_CACHE_MAX = 200;

interface InFlightVisualVerify {
  promise: Promise<VisualVerifyResult | null>;
  controller: AbortController;
  subscribers: number;
}

const visualVerifyCache = new Map<string, VisualVerifyResult>();
const visualVerifyInFlight = new Map<string, InFlightVisualVerify>();

function visualVerifyCacheKey(language: FenceLanguage, code: string): string {
  return `${language}\0${code}`;
}

function storeVisualVerifyCache(key: string, result: VisualVerifyResult): void {
  if (visualVerifyCache.has(key)) {
    visualVerifyCache.delete(key);
  } else if (visualVerifyCache.size >= VISUAL_VERIFY_CACHE_MAX) {
    const oldest = visualVerifyCache.keys().next().value;
    if (oldest !== undefined) visualVerifyCache.delete(oldest);
  }
  visualVerifyCache.set(key, result);
}

/** Clear cached visual verification results (intended for tests). */
export function clearVisualVerifyCache(): void {
  for (const entry of visualVerifyInFlight.values()) {
    entry.controller.abort();
  }
  visualVerifyInFlight.clear();
  visualVerifyCache.clear();
}

function parseVisualVerifyResponse(data: Partial<VisualVerifyResult>): VisualVerifyResult {
  return {
    ok: Boolean(data.ok),
    warnings: Array.isArray(data.warnings) ? data.warnings.map(String) : [],
    issues: Array.isArray(data.issues) ? data.issues.map(String) : [],
  };
}

async function requestVisualVerify(
  code: string,
  signal: AbortSignal,
): Promise<{ result: VisualVerifyResult | null; cacheable: boolean }> {
  if (typeof fetch !== "function") return { result: null, cacheable: false };
  try {
    const response = await fetch(VISUAL_VERIFY_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ html: code }),
      signal,
    });
    if (!response) return { result: null, cacheable: false };
    if (!response.ok) {
      return {
        result: { ok: false, warnings: [], issues: [`HTTP ${response.status}`] },
        cacheable: false,
      };
    }
    const data = (await response.json()) as Partial<VisualVerifyResult>;
    return { result: parseVisualVerifyResponse(data), cacheable: true };
  } catch {
    // Aborted, offline, or unmocked relative-URL fetch in unit tests: stay silent.
    return { result: null, cacheable: false };
  }
}

export function RenderedFence({
  language,
  code,
  title,
  source,
  sourceLanguage,
  themed,
  streaming = false,
  action,
}: {
  language: FenceLanguage;
  code: string;
  /** The figure's caption; a visual's own `<title>` when left out. */
  title?: string;
  /** What Source and Copy show, when the drawing was made from something else (a diagram's text). */
  source?: string;
  sourceLanguage?: string;
  themed?: boolean;
  /** While true, hold off on automatic verification until the markup stops streaming. */
  streaming?: boolean;
  /** What stands at the end of the figure's foot: a stored page's download. */
  action?: ReactNode;
}) {
  const t = useT();
  const theme = useThemeValue();
  const cacheKey = visualVerifyCacheKey(language, code);
  const [mode, setMode] = useState<"rendered" | "source">("rendered");
  const [copied, setCopied] = useState(false);
  const [scripts, setScripts] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [verifyResult, setVerifyResult] = useState<VisualVerifyResult | null>(() => visualVerifyCache.get(cacheKey) ?? null);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const manualControllerRef = useRef<AbortController | null>(null);
  const mountedRef = useRef(true);
  const written = source ?? code;
  const caption = title ?? visualTitle(code);
  const name = caption || t("outputs_view.visual_name");
  const runnable = language === "html" && hasScripts(code);
  const offersRun = runnable && !scripts && mode === "rendered";

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      manualControllerRef.current?.abort();
      manualControllerRef.current = null;
    };
  }, []);

  useEffect(() => {
    setDetailsOpen(false);
    const trimmed = code.trim();
    if (streaming || !trimmed) {
      setVerifyResult(null);
      setVerifying(false);
      return;
    }

    const cached = visualVerifyCache.get(cacheKey);
    if (cached) {
      setVerifyResult(cached);
      setVerifying(false);
      return;
    }

    setVerifyResult(null);
    let cancelled = false;

    let entry = visualVerifyInFlight.get(cacheKey);
    if (!entry) {
      const controller = new AbortController();
      const created: InFlightVisualVerify = {
        controller,
        subscribers: 0,
        promise: requestVisualVerify(code, controller.signal).then(({ result, cacheable }) => {
          if (visualVerifyInFlight.get(cacheKey) === created) {
            visualVerifyInFlight.delete(cacheKey);
          }
          if (result && cacheable) {
            storeVisualVerifyCache(cacheKey, result);
          }
          return result;
        }),
      };
      visualVerifyInFlight.set(cacheKey, created);
      entry = created;
    }

    entry.subscribers += 1;
    const activeEntry = entry;
    void activeEntry.promise.then((result) => {
      if (cancelled || !mountedRef.current || !result) return;
      setVerifyResult(result);
      setVerifying(false);
    });

    return () => {
      cancelled = true;
      activeEntry.subscribers -= 1;
      if (activeEntry.subscribers <= 0 && visualVerifyInFlight.get(cacheKey) === activeEntry) {
        activeEntry.controller.abort();
        visualVerifyInFlight.delete(cacheKey);
      }
    };
  }, [cacheKey, code, streaming]);

  const copy = () => {
    void robustCopy(written).then((ok) => {
      if (!ok) return;
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    });
  };

  const verifyVisual = async () => {
    if (verifying || !code.trim()) return;
    manualControllerRef.current?.abort();
    const controller = new AbortController();
    manualControllerRef.current = controller;
    setVerifying(true);
    try {
      const { result, cacheable } = await requestVisualVerify(code, controller.signal);
      if (controller.signal.aborted || !mountedRef.current) return;
      if (result) {
        if (cacheable) storeVisualVerifyCache(cacheKey, result);
        setVerifyResult(result);
      } else {
        setVerifyResult({ ok: false, warnings: [], issues: [t("outputs_view.visual_verify")] });
      }
    } finally {
      if (manualControllerRef.current === controller) {
        manualControllerRef.current = null;
      }
      if (mountedRef.current) {
        setVerifying(false);
      }
    }
  };

  const onBadgeClick = () => {
    if (verifyResult) {
      setDetailsOpen((open) => !open);
      return;
    }
    void verifyVisual();
  };

  const openInIdeBrowser = () => {
    const doc = visualDocument(code, {
      language,
      theme,
      token: "ide-preview",
      nonce: makeNonce(),
      scripts,
      themed,
      fill: true,
    });
    const url = `data:text/html;charset=utf-8,${encodeURIComponent(doc)}`;
    useIdeBrowserLinkStore.getState().request(url);
    useIdeSidePanelStore.getState().openTab("browser");
  };

  const verifyStatus = !verifyResult
    ? "idle"
    : !verifyResult.ok
      ? "error"
      : verifyResult.warnings.length > 0
        ? "warning"
        : "verified";
  const verifyTooltip = !verifyResult
    ? t("outputs_view.visual_verify")
    : [...verifyResult.issues, ...verifyResult.warnings].join("\n") || t("outputs_view.visual_verified");
  const verifyLabel = verifying
    ? t("outputs_view.visual_verifying")
    : verifyStatus === "verified"
      ? t("outputs_view.visual_verified")
      : verifyStatus === "warning"
        ? t("outputs_view.visual_verify_warnings").replace("{count}", String(verifyResult?.warnings.length ?? 0))
        : verifyStatus === "error"
          ? t("outputs_view.visual_verify_issues").replace("{count}", String(verifyResult?.issues.length ?? 0))
          : "";

  return (
    <Dialog.Root open={expanded} onOpenChange={setExpanded}>
      <figure className={FIGURE} data-testid="rendered-fence" data-language={sourceLanguage ?? language} data-mode={mode}>
        <div className="flex flex-wrap items-center justify-end gap-0.5 px-2 py-1">
          <button
            type="button"
            data-testid="visual-verify-badge"
            data-status={verifyStatus}
            disabled={verifying}
            aria-expanded={verifyResult ? detailsOpen : undefined}
            onClick={onBadgeClick}
            title={verifyTooltip}
            aria-label={verifyLabel || t("outputs_view.visual_verify")}
            className={cn(
              "inline-flex h-7 items-center gap-1 rounded-md px-1.5 text-[11px] font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
              verifyStatus === "verified" && "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400",
              verifyStatus === "warning" && "bg-amber-500/15 text-amber-600 dark:text-amber-400",
              verifyStatus === "error" && "bg-destructive/15 text-destructive",
              verifyStatus === "idle" && "text-muted-foreground hover:bg-secondary hover:text-foreground",
            )}
          >
            {verifying ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />
            ) : verifyStatus === "error" ? (
              <ShieldX className="h-3.5 w-3.5" aria-hidden />
            ) : verifyStatus === "warning" ? (
              <ShieldAlert className="h-3.5 w-3.5" aria-hidden />
            ) : (
              <ShieldCheck className="h-3.5 w-3.5" aria-hidden />
            )}
            {verifyLabel ? <span>{verifyLabel}</span> : null}
          </button>
          <button
            type="button"
            data-testid="visual-open-ide-browser"
            className={TOOL}
            onClick={openInIdeBrowser}
            title={t("outputs_view.visual_open_ide_browser")}
            aria-label={t("outputs_view.visual_open_ide_browser")}
          >
            <Globe className="h-3.5 w-3.5" aria-hidden />
          </button>
          <button type="button" className={TOOL} onClick={() => setMode(mode === "rendered" ? "source" : "rendered")}
            aria-label={t(mode === "rendered" ? "outputs_view.fence_source" : "outputs_view.fence_rendered")}
            title={t(mode === "rendered" ? "outputs_view.fence_source" : "outputs_view.fence_rendered")}>
            {mode === "rendered" ? <Code2 className="h-3.5 w-3.5" aria-hidden /> : <Eye className="h-3.5 w-3.5" aria-hidden />}
          </button>
          <button type="button" className={TOOL} onClick={copy}
            title={t("docs_content.copy_code")} aria-label={copied ? t("docs_content.code_copied") : t("docs_content.copy_code")}>
            {copied ? <Check className="h-3.5 w-3.5" aria-hidden /> : <Copy className="h-3.5 w-3.5" aria-hidden />}
          </button>
          <Dialog.Trigger asChild>
            <button type="button" className={TOOL} title={t("outputs_view.visual_expand")} aria-label={t("outputs_view.visual_expand")} data-testid="visual-expand">
              <Maximize2 className="h-3.5 w-3.5" aria-hidden />
            </button>
          </Dialog.Trigger>
        </div>
        {mode === "source" ? (
          <CodeBlock language={sourceLanguage ?? language} code={written} chrome={false} />
        ) : (
          <InlineHtmlFrame html={code} title={name} language={language} scripts={scripts} themed={themed} />
        )}
        {detailsOpen && verifyResult ? (
          <div
            data-testid="visual-verify-details"
            className="border-t border-border bg-muted/30 px-3 py-2 text-xs text-foreground"
          >
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0 flex-1 space-y-1">
                {verifyResult.issues.length === 0 && verifyResult.warnings.length === 0 ? (
                  <div className="flex items-center gap-1.5 text-emerald-600 dark:text-emerald-400">
                    <ShieldCheck className="h-3.5 w-3.5 shrink-0" aria-hidden />
                    <span>{t("outputs_view.visual_verified")}</span>
                  </div>
                ) : (
                  <ul className="space-y-1">
                    {verifyResult.issues.map((issue, index) => (
                      <li key={`issue-${index}`} className="flex items-start gap-1.5 text-destructive">
                        <ShieldX className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
                        <span>{issue}</span>
                      </li>
                    ))}
                    {verifyResult.warnings.map((warning, index) => (
                      <li key={`warning-${index}`} className="flex items-start gap-1.5 text-amber-600 dark:text-amber-400">
                        <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
                        <span>{warning}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
              <div className="flex shrink-0 items-center gap-1">
                <button
                  type="button"
                  data-testid="visual-verify-rerun"
                  disabled={verifying}
                  onClick={() => void verifyVisual()}
                  className="inline-flex items-center gap-1 rounded-md border border-border bg-background px-2 py-0.5 text-[11px] font-medium text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50"
                >
                  <RefreshCw className={cn("h-3 w-3", verifying && "animate-spin")} aria-hidden />
                  <span>{t("outputs_view.visual_verify")}</span>
                </button>
                <button
                  type="button"
                  onClick={() => setDetailsOpen(false)}
                  aria-label={t("common.close")}
                  className="rounded p-0.5 text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <X className="h-3.5 w-3.5" aria-hidden />
                </button>
              </div>
            </div>
          </div>
        ) : null}
        {/* One foot at most: what the figure is, and what the reader can do with it. */}
        {caption || offersRun || action ? (
          <figcaption className="flex min-h-9 items-center gap-3 border-t border-border px-3 py-1.5 text-xs text-muted-foreground">
            <span className="min-w-0 flex-1 truncate">{caption || (offersRun ? t("outputs_view.fence_scripts_off") : "")}</span>
            {offersRun ? (
              <button type="button" onClick={() => setScripts(true)} data-testid="inline-html-run-scripts"
                title={caption ? `${t("outputs_view.fence_scripts_off")} ${t("outputs_view.fence_run_scripts_hint")}` : t("outputs_view.fence_run_scripts_hint")}
                className="inline-flex shrink-0 items-center gap-1.5 rounded-md px-2 py-0.5 font-medium text-foreground transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                <Play className="h-3 w-3" aria-hidden />{t("outputs_view.fence_run_scripts")}
              </button>
            ) : null}
            {action}
          </figcaption>
        ) : null}
      </figure>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-background/90" />
        <Dialog.Content aria-describedby={undefined} data-testid="visual-full-view"
          className="fixed inset-4 z-50 flex flex-col overflow-hidden rounded-xl border border-border bg-card text-foreground shadow-xl sm:inset-8">
          <div className="flex shrink-0 items-center gap-3 border-b border-border px-4 py-2.5">
            <Dialog.Title className="min-w-0 flex-1 truncate text-sm">{name}</Dialog.Title>
            <Dialog.Close aria-label={t("common.close")} className="rounded p-1 text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
              <X aria-hidden className="h-4 w-4" />
            </Dialog.Close>
          </div>
          <div className="min-h-0 flex-1">
            <InlineHtmlFrame html={code} title={name} language={language} scripts={scripts} themed={themed} fill />
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
