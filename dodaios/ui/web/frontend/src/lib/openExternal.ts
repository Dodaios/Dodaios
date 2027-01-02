import { getElectronDesktopBridge } from "./electronBrowser";

/**
 * Open an external URL in the user's *real* browser.
 *
 * Why this exists:
 * 1. Inside the Electron desktop shell, `window.dodaiosDesktop.openExternal`
 *    calls `shell.openExternal(url)` directly from the foreground Electron
 *    process, which preserves OS foreground focus and honors the user's
 *    configured default browser profile (e.g. Chrome `--profile-directory`).
 * 2. Inside the pywebview (WebView2) shell, `window.open` / `target="_blank"`
 *    is silently dropped, so we ask the local backend
 *    (`POST /api/settings/open-external`) to launch the OS default browser.
 * 3. On a remote/VPS server with no local display, the backend reports
 *    `{opened: false}` and we fall back to `window.open` so the URL opens in
 *    the user's own remote browser.
 */

/**
 * Whether `url` may be handed to `window.open` of this window.
 *
 * The backend bridge checks an address itself before it opens anything. The
 * fallback tab has no such check, and addresses reach it from outside the app
 * (a marketplace entry, a skill's homepage, a link in an answer): only web
 * and mail addresses open there.
 */
export function opensInATab(url: string): boolean {
  return browserAddress(url) !== null;
}

/** Return the normalized href only for http(s) URLs, else null. */
export function safeHttpUrl(raw: string | null | undefined): string | null {
  if (!raw) return null;
  try {
    const parsed = new URL(raw.trim());
    if (!parsed.username && !parsed.password && (parsed.protocol === "http:" || parsed.protocol === "https:")) {
      return parsed.href;
    }
  } catch {
    // Reject malformed or non-HTTP(S) schemes such as javascript:.
  }
  return null;
}

/** Open `raw` in a new tab only if it is a valid http(s) URL. */
export function openSafeHttpUrl(raw: string | null | undefined): void {
  const safe = safeHttpUrl(raw);
  if (safe) window.open(safe, "_blank", "noopener,noreferrer");
}

function browserAddress(raw: string): string | null {
  const value = raw.trim();
  if (!/^(https?:\/\/|mailto:)/i.test(value) || /[\u0000-\u001f\u007f]/.test(value)) return null;
  try {
    const url = new URL(value);
    if (url.username || url.password) return null;
    if (url.protocol === "mailto:" && url.pathname) return url.href;
    return url.protocol === "https:" || url.protocol === "http:" ? url.href : null;
  } catch {
    return null;
  }
}

function openInThisBrowser(raw: string): Window | null {
  const url = browserAddress(raw);
  if (!url) return null;
  try {
    return window.open(url, "_blank", "noopener,noreferrer");
  } catch {
    return null;
  }
}

/**
 * Open `url` in the user's browser. Resolves true when a browser was
 * reached (Electron desktop shell, backend bridge, or a fallback tab),
 * false otherwise. Never throws.
 * Tries Electron's native `shell.openExternal` bridge first (preserves
 * foreground focus and default browser profile), then the local backend
 * bridge, and finally falls back to a `window.open` tab.
 */
export async function openExternalUrl(url: string): Promise<boolean> {
  const address = browserAddress(url);
  if (!address) return false;
  url = address;
  const desktop = getElectronDesktopBridge();
  if (desktop && typeof desktop.openExternal === "function") {
    try {
      const res = await desktop.openExternal(url);
      if (res?.ok) return true;
    } catch {
      // Electron IPC failed or OS handler errored — fall through to backend bridge.
    }
  }
  try {
    const res = await fetch("/api/settings/open-external", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url }),
    });
    if (res.ok) {
      const data = (await res.json().catch(() => null)) as { opened?: boolean } | null;
      if (data?.opened) return true;
    }
  } catch {
    // Bridge unreachable — fall through to a best-effort window.open.
  }
  try {
    const tab = openInThisBrowser(url);
    return tab !== null;
  } catch {
    return false;
  }
}
