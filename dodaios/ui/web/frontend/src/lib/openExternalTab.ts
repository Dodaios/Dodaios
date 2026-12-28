import { hasEmbeddedDesktopBridge } from "./embeddedDesktop";
import { openExternalUrl } from "./openExternal";

export interface ReservedExternalTab {
  /** Navigate the pre-opened tab to `url`, or fall back to `openExternalUrl`. */
  open: (url: string) => Promise<boolean>;
  /** Close the unused blank tab if the flow fails or needs no browser page. */
  cancel: () => void;
}

export function safeTabHttpUrl(raw: string): string | null {
  const value = raw.trim();
  if (!value || /[\u0000-\u001f\u007f]/.test(value)) return null;
  try {
    const parsed = new URL(value);
    if (
      !parsed.username &&
      !parsed.password &&
      (parsed.protocol === "http:" || parsed.protocol === "https:")
    ) {
      return parsed.href;
    }
  } catch {
    // Reject malformed or non-HTTP(S) schemes such as javascript: or mailto:.
  }
  return null;
}

function closeQuietly(win: Window): void {
  try {
    if (!win.closed) win.close();
  } catch {
    // Window already closed or no longer reachable.
  }
}

/**
 * Reserve a browser tab synchronously during a user click before an async
 * `/connect/start` round-trip returns the provider's sign-in URL.
 *
 * Inside Electron or pywebview (`hasEmbeddedDesktopBridge()`), the native
 * shell or local backend opens the OS browser directly, so nothing is opened
 * here. In a normal web browser (especially against a headless/remote server
 * where `/api/settings/open-external` returns `{opened: false}`), calling
 * `window.open` after an async `fetch` loses user activation and is blocked by
 * popup blockers. Reserving an `about:blank` tab inside the click gesture,
 * severing `opener`, and navigating it once the URL arrives keeps browser
 * sign-in working reliably without duplicating tabs.
 */
export function reserveExternalTab(): ReservedExternalTab {
  let child: Window | null = null;
  if (typeof window !== "undefined" && !hasEmbeddedDesktopBridge()) {
    try {
      const opened = window.open("about:blank", "_blank");
      if (opened) {
        // Sever opener on the blank document before any external URL loads.
        opened.opener = null;
        if (opened.opener !== null) {
          closeQuietly(opened);
        } else {
          child = opened;
        }
      }
    } catch {
      // Popup blocked or non-browser DOM — fall back to openExternalUrl.
      child = null;
    }
  }

  const cancel = (): void => {
    if (!child) return;
    const pending = child;
    child = null;
    closeQuietly(pending);
  };

  const open = async (url: string): Promise<boolean> => {
    const pending = child;
    child = null;
    const safe = safeTabHttpUrl(url);
    if (!safe) {
      if (pending) closeQuietly(pending);
      return false;
    }
    if (pending) {
      let stillBlank = false;
      try {
        // If the user navigated the blank tab elsewhere while waiting, never
        // overwrite or close their tab; open a fresh one instead.
        stillBlank =
          !pending.closed &&
          (pending.location.href === undefined || pending.location.href === "about:blank");
      } catch {
        stillBlank = false;
      }
      if (stillBlank) {
        try {
          pending.location.replace(safe);
        } catch {
          closeQuietly(pending);
          return openExternalUrl(safe);
        }
        try {
          pending.focus?.();
        } catch {
          // Focus refusal must not close an already-navigated tab.
        }
        return true;
      }
    }
    return openExternalUrl(safe);
  };

  return { open, cancel };
}

/**
 * Open an already-known external HTTP(S) URL synchronously inside a click
 * handler. Validates the URL before reserving a tab so invalid URLs never
 * flash an `about:blank` window, then preserves single-tab fallback semantics.
 */
export async function openExternalTabNow(url: string): Promise<boolean> {
  const safe = safeTabHttpUrl(url);
  if (!safe) return false;
  return reserveExternalTab().open(safe);
}

