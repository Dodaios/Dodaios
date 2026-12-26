import { hasEmbeddedDesktopBridge } from "./embeddedDesktop";

export const CANOPY_WINDOW = "/?view=canopy&solo=1";
let player: Window | null = null;
let opening: Promise<boolean> | null = null;

// The click that opens the window also starts the studio, so the scene loads
// while the window is still on its way. An outdated studio is replaced before
// its start. The window asks for both again and shows every failure.
async function wakeStudio() {
  try {
    for (const step of ["update", "start"]) {
      await fetch(`/api/downloads/canopy/${step}`, {
        method: "POST",
        mode: "same-origin",
        credentials: "same-origin",
        cache: "no-store",
        redirect: "error",
      });
    }
  } catch {
    // Offline here means that the window cannot reach the app either.
  }
}

async function detachNative(): Promise<boolean> {
  void wakeStudio();
  const request = new AbortController();
  const timer = window.setTimeout(() => request.abort(), 8000);
  try {
    const reply = await fetch("/api/window/detach", {
      method: "POST",
      mode: "same-origin",
      credentials: "same-origin",
      redirect: "error",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ view: "canopy" }),
      signal: request.signal,
    });
    if (!reply.ok) return false;
    const result = await reply.json();
    return result?.ok === true && result.view === "canopy";
  } catch {
    // Older shells and interrupted requests can still use the in-app player.
    return false;
  } finally {
    window.clearTimeout(timer);
  }
}

function openBrowserWindow(): boolean {
  // Open synchronously inside the user's gesture. Keep a handle only for focus.
  if (player && !player.closed) {
    try {
      player.focus();
      return true;
    } catch {
      // The window is no longer available to this browsing context.
      player = null;
    }
  }
  let child: Window | null = null;
  try {
    const width = Math.min(1440, window.screen.availWidth || 1280);
    const height = Math.min(Math.round(width * 9 / 16) + 52, window.screen.availHeight || 900);
    child = window.open("about:blank", "_blank",
      `popup=yes,width=${width},height=${height},resizable=yes,scrollbars=yes`);
    if (!child) return false;
    // Sever the opener on the empty document before any application code runs.
    child.opener = null;
    if (child.opener !== null) {
      child.close();
      return false;
    }
    child.location.replace(new URL(CANOPY_WINDOW, window.location.origin).href);
    player = child;
    return true;
  } catch {
    // A policy-blocked popup must leave the existing workspace usable.
    child?.close();
    return false;
  }
}

/** Open the campus only from a click. A second click reuses its running scene. */
export function openCanopyWindow(): Promise<boolean> {
  if (!opening) {
    const attempt = hasEmbeddedDesktopBridge() ? detachNative() : Promise.resolve(openBrowserWindow());
    opening = attempt.then((ok) => {
      if (ok) {
        void import("@/views/canopyLink").then((m) => m.listenForCanopy())
          .catch(() => { /* The player works without a return shortcut. */ });
      }
      return ok;
    }).finally(() => { opening = null; });
  }
  return opening;
}
