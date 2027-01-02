"use strict";

/**
 * Derive a clean, standard Chromium User-Agent string from Electron's default UA.
 *
 * Electron appends both the app name (e.g. `Dodaios/6.0.0`) and `Electron/45.x`
 * to its default User-Agent string. Major sites (Google Sign-In, Cloudflare,
 * some banking and SaaS portals) treat `Electron/` tokens as an embedded WebView
 * and block authentication. Stripping only those two tokens preserves the exact
 * platform, OS version, AppleWebKit, Chrome, and Safari versions so websites see
 * the genuine Chromium engine that is rendering them.
 */
function sanitizeChromeUserAgent(rawUa) {
  if (typeof rawUa !== "string" || !rawUa.trim()) {
    return "";
  }
  const cleaned = rawUa
    .replace(/\s+Electron\/[^\s]+/g, "")
    .replace(/\s+(?:Dodaios|dodaios-electron-shell)\/[^\s]+/gi, "")
    .replace(/\s{2,}/g, " ")
    .trim();
  return cleaned;
}

/**
 * Return true only for navigable web addresses (`http:` or `https:`).
 * Blocks `file:`, `javascript:`, `chrome:`, `data:`, and custom OS handlers
 * from being opened directly inside an embedded browser surface.
 */
function isAllowedWebUrl(rawUrl) {
  if (typeof rawUrl !== "string" || !rawUrl.trim()) {
    return false;
  }
  try {
    const parsed = new URL(rawUrl.trim());
    return (parsed.protocol === "http:" || parsed.protocol === "https:") && Boolean(parsed.hostname);
  } catch {
    return false;
  }
}

/**
 * Decide whether a `window.open` request looks like an authentication / OAuth
 * popup that needs its own child window sharing the opener's session partition
 * (so `window.opener.postMessage` completes sign-in) versus a normal link that
 * should open as a new tab inside the in-app browser.
 */
function shouldOpenAsAuthPopup(url, features) {
  const feat = typeof features === "string" ? features.toLowerCase() : "";
  const hasPopupBounds =
    feat.includes("popup") ||
    (feat.includes("width=") && feat.includes("height="));
  if (hasPopupBounds) {
    return true;
  }
  try {
    const parsed = new URL(url);
    const host = parsed.hostname.toLowerCase();
    const path = parsed.pathname.toLowerCase();
    const authHost =
      host === "accounts.google.com" ||
      host === "login.microsoftonline.com" ||
      host === "login.live.com" ||
      host === "appleid.apple.com" ||
      host.endsWith(".auth0.com") ||
      host.endsWith(".okta.com");
    const authPath =
      path.includes("/oauth") ||
      path.includes("/authorize") ||
      path.includes("/signin") ||
      path.includes("/login/oauth");
    return authHost || authPath;
  } catch {
    return false;
  }
}

/**
 * A person's name for the app that handles web links, from what
 * `app.getApplicationNameForProtocol` answers: macOS and Windows give the
 * app's name, Linux its desktop entry ("google-chrome.desktop" reads
 * "Google Chrome", "org.mozilla.firefox.desktop" reads "Firefox").
 */
function browserDisplayName(handler) {
  const name = typeof handler === "string" ? handler.trim() : "";
  if (!name.endsWith(".desktop")) return name;
  return name
    .slice(0, -".desktop".length)
    .split(".")
    .pop()
    .split(/[-_]+/)
    .filter(Boolean)
    .map((word) => word[0].toUpperCase() + word.slice(1))
    .join(" ");
}

module.exports = {
  sanitizeChromeUserAgent,
  isAllowedWebUrl,
  shouldOpenAsAuthPopup,
  browserDisplayName,
};
