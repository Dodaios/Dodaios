const LOCAL_HOST = /^(localhost|127(?:\.\d{1,3}){3}|\[::1\]|0\.0\.0\.0)(?::\d+)?(?:[/?#]|$)/i;
const BARE_PORT = /^:?\d{2,5}(?:[/?#]|$)/;
const SCHEME = /^[a-z][a-z\d+.-]*:\/\//i;
// One word and nothing else: no dot, port, path or scheme ("github", "wetter").
const ONE_WORD = /^[^\s./:?#]+$/;
const GOOGLE_HOST = /^(?:(?:www|ipv4|ipv6)\.)?google\.[a-z.]+$/i;

export const BROWSER_URL_KEY = "jarvis.agenticIde.browserUrl.v1";
const SEARCH_ENGINE_KEY = "jarvis.agenticIde.browserSearchEngine.v1";

/** Start-page shortcuts also resolve when their names are typed in the address bar. */
export const browserShortcuts = [
  { name: "GitHub", url: "https://github.com/" },
  { name: "GitLab", url: "https://gitlab.com/" },
  { name: "MDN", url: "https://developer.mozilla.org/" },
] as const;

export type BrowserSearchEngineId = "duckduckgo" | "ecosia" | "bing" | "google";

export interface BrowserSearchEngine {
  id: BrowserSearchEngineId;
  name: string;
  buildUrl: (query: string) => string;
}

/**
 * Search engines offered from the in-app browser's address bar.
 *
 * DuckDuckGo is the default because the in-app browser runs in an isolated,
 * unsigned-in Chromium partition where Google Search routinely redirects to
 * its `/sorry/index` reCAPTCHA interstitial.
 */
export const BROWSER_SEARCH_ENGINES: readonly BrowserSearchEngine[] = [
  {
    id: "duckduckgo",
    name: "DuckDuckGo",
    buildUrl: (query) => `https://duckduckgo.com/?q=${encodeURIComponent(query)}`,
  },
  {
    id: "ecosia",
    name: "Ecosia",
    buildUrl: (query) => `https://www.ecosia.org/search?q=${encodeURIComponent(query)}`,
  },
  {
    id: "bing",
    name: "Bing",
    buildUrl: (query) => `https://www.bing.com/search?q=${encodeURIComponent(query)}`,
  },
  {
    id: "google",
    name: "Google",
    buildUrl: (query) => `https://www.google.com/search?q=${encodeURIComponent(query)}`,
  },
];

export const DEFAULT_BROWSER_SEARCH_ENGINE: BrowserSearchEngineId = "duckduckgo";

export function getBrowserSearchEngine(): BrowserSearchEngineId {
  try {
    const stored = localStorage.getItem(SEARCH_ENGINE_KEY);
    if (BROWSER_SEARCH_ENGINES.some((engine) => engine.id === stored)) {
      return stored as BrowserSearchEngineId;
    }
  } catch {
    // Browsing still works when storage is unavailable.
  }
  return DEFAULT_BROWSER_SEARCH_ENGINE;
}

export function setBrowserSearchEngine(id: BrowserSearchEngineId): void {
  try {
    localStorage.setItem(SEARCH_ENGINE_KEY, id);
  } catch {
    // Browsing still works when storage is unavailable.
  }
}

/**
 * True for ephemeral anti-bot / human-verification interstitial URLs (such as
 * Google's `/sorry/index?...` reCAPTCHA redirect or Cloudflare's challenge
 * path). Persisting or auto-restoring these traps the user on a stale
 * verification screen every time the Browser tab opens.
 */
export function isTransientChallengeUrl(raw: string): boolean {
  if (!raw) return false;
  try {
    const parsed = new URL(raw.trim());
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return false;
    const path = parsed.pathname.toLowerCase();
    if (GOOGLE_HOST.test(parsed.hostname) && (path === "/sorry" || path.startsWith("/sorry/"))) {
      return true;
    }
    if (path.startsWith("/cdn-cgi/challenge-platform")) {
      return true;
    }
    return false;
  } catch {
    return false;
  }
}

export function restoredBrowserAddress(): string {
  try {
    const value = localStorage.getItem(BROWSER_URL_KEY) || "";
    if (!/^https?:\/\//i.test(value)) return "";
    if (isTransientChallengeUrl(value)) {
      localStorage.removeItem(BROWSER_URL_KEY);
      return "";
    }
    return value;
  } catch {
    return "";
  }
}

export function forgetBrowserAddress(): void {
  try {
    localStorage.removeItem(BROWSER_URL_KEY);
  } catch {
    // Browsing still works when storage is unavailable.
  }
}

export function rememberBrowserAddress(url: string): void {
  if (!/^https?:\/\//i.test(url)) return;
  if (isTransientChallengeUrl(url)) {
    forgetBrowserAddress();
    return;
  }
  try {
    localStorage.setItem(BROWSER_URL_KEY, url);
  } catch {
    // Browsing still works when storage is unavailable.
  }
}

/** Where a search from the address bar goes. */
export function searchAddress(
  query: string,
  engineId: BrowserSearchEngineId = getBrowserSearchEngine(),
): string {
  const engine =
    BROWSER_SEARCH_ENGINES.find((item) => item.id === engineId) ?? BROWSER_SEARCH_ENGINES[0];
  return engine.buildUrl(query.trim());
}

export type BrowserInput =
  | { kind: "address"; url: string }
  | { kind: "search"; query: string; url: string };

/**
 * What the reader typed into the address bar: an address to load, or a search.
 *
 * An unknown single word without a dot and anything with spaces is a
 * search, as in every browser's address bar; `localhost` stays an address.
 * Without this, "github" became `https://github/`, a host that does not
 * exist, and text with spaces did nothing at all.
 */
export function readBrowserInput(
  raw: string,
  engineId?: BrowserSearchEngineId,
): BrowserInput | null {
  const text = raw.trim();
  if (!text) return null;
  const shortcut = browserShortcuts.find((site) => site.name.toLowerCase() === text.toLowerCase());
  if (shortcut) return { kind: "address", url: shortcut.url };
  if (/\s/.test(text) || (ONE_WORD.test(text) && !LOCAL_HOST.test(text) && !BARE_PORT.test(text))) {
    return { kind: "search", query: text, url: searchAddress(text, engineId) };
  }
  const url = normalizeBrowserAddress(text);
  return url ? { kind: "address", url } : null;
}

/**
 * Turn what the reader typed into an address the browser surface can load.
 *
 * A bare port (`5173`, `:5173`) and a local host go over plain http, the way
 * dev servers listen; anything else without a scheme gets https. Only web
 * schemes pass: `javascript:`, `file:` and friends return null.
 */
export function normalizeBrowserAddress(raw: string): string | null {
  const text = raw.trim();
  if (!text || /\s/.test(text)) return null;
  let candidate: string;
  if (BARE_PORT.test(text)) candidate = `http://localhost:${text.replace(/^:/, "")}`;
  else if (SCHEME.test(text)) candidate = text;
  else if (LOCAL_HOST.test(text)) candidate = `http://${text}`;
  else candidate = `https://${text}`;
  try {
    const parsed = new URL(candidate);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
    if (!parsed.hostname) return null;
    return parsed.href;
  } catch {
    return null;
  }
}

/**
 * The word a stored address was made from, when the old address bar turned a
 * search word into a host (`https://github/`): one label, https, no port, no
 * path. Such a host never answers, so the panel offers the word again instead.
 */
export function wordFromBrokenAddress(url: string): string | null {
  try {
    const parsed = new URL(url);
    const host = parsed.hostname;
    if (parsed.protocol !== "https:" || parsed.port || host.includes(".") || host.includes(":")) return null;
    if (isLocalBrowserAddress(url) || (parsed.pathname !== "/" && parsed.pathname !== "")) return null;
    if (parsed.search || parsed.hash) return null;
    return host;
  } catch {
    return null;
  }
}

/**
 * A local address (a dev server on this machine): no site policy to ask about. Only
 * hosts the app's frame policy names (`_APP_PAGE_CSP`, surface_security.py); a page on
 * another 127.x address would stay blank, so it opens in the live view.
 */
export function localPreviewUrl(raw: string): string | null {
  try {
    const url = new URL(raw);
    if (url.protocol !== "http:" && url.protocol !== "https:") return null;
    const host = url.hostname;
    if (!/^(localhost|127\.0\.0\.1|\[::1\]|0\.0\.0\.0)$/.test(host)) return null;
    const port = url.port ? ":" + url.port : "";
    const path = host + port + url.pathname + url.search + url.hash;
    return url.protocol === "https:" ? "https://" + path : "http://" + path;
  } catch {
    return null;
  }
}

export function isLocalBrowserAddress(url: string): boolean {
  return localPreviewUrl(url) !== null;
}

const FRAME_SANDBOX = "allow-scripts allow-forms allow-popups allow-modals allow-downloads";

function isLoopbackHost(host: string): boolean {
  return /^(localhost|127(?:\.\d{1,3}){3}|\[::1\]|::1|0\.0\.0\.0)$/.test(host.toLowerCase());
}

function defaultPort(protocol: string): string {
  return protocol === "https:" ? "443" : protocol === "http:" ? "80" : "";
}

/**
 * The `sandbox` of the frame that shows `url`.
 *
 * A dev server needs its own origin (storage, its API), so a framed page
 * keeps it. The one exception is an address of the app itself (including
 * loopback aliases such as `localhost` vs `127.0.0.1` on the same port):
 * a frame with both scripts and its origin is no sandbox at all there, and
 * whatever the app's address serves would run with the app's own rights.
 */
export function browserFrameSandbox(url: string, appOrigin: string = window.location.origin): string {
  let own = true;
  try {
    const target = new URL(url);
    const app = new URL(appOrigin);
    if (target.origin === app.origin) {
      own = true;
    } else if (
      target.protocol === app.protocol &&
      (target.port || defaultPort(target.protocol)) === (app.port || defaultPort(app.protocol)) &&
      isLoopbackHost(target.hostname) &&
      isLoopbackHost(app.hostname)
    ) {
      own = true;
    } else {
      own = false;
    }
  } catch {
    // An address that does not parse gets the tighter sandbox.
  }
  return own ? FRAME_SANDBOX : `${FRAME_SANDBOX} allow-same-origin`;
}
