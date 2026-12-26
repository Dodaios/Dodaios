import { useCallback, useEffect, useState } from "react";
import { Copy, Minus, Square, X } from "lucide-react";

import { getElectronDesktopBridge, type ElectronWindowChromeSnapshot } from "@/lib/electronBrowser";
import { hasEmbeddedDesktopBridge, isMacClient } from "@/lib/embeddedDesktop";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { useEventStore } from "@/store/events";
import { windowIdentity } from "@/lib/sectionWindows";

export interface DesktopChrome {
  frameless: boolean;
  controls: "leading" | "trailing" | "none";
  maximized: boolean;
}

const IDLE: DesktopChrome = { frameless: false, controls: "none", maximized: false };
const CHROME_RETRY_DELAYS_MS = [250, 500, 1000, 2000] as const;

function parseChromeSnapshot(body: ElectronWindowChromeSnapshot | null | undefined): DesktopChrome | null {
  if (!body || body.ok === false) return null;
  const controls =
    body.controls === "leading" || body.controls === "trailing" ? body.controls : "none";
  return {
    frameless: Boolean(body.frameless),
    controls,
    maximized: Boolean(body.maximized),
  };
}

function initialDesktopChrome(): DesktopChrome {
  if (typeof window === "undefined") return IDLE;
  const bridge = getElectronDesktopBridge();
  if (!bridge) return IDLE;
  const solo = useEventStore.getState().solo;
  const isMac = typeof navigator !== "undefined" && isMacClient(navigator.userAgent);
  if (!solo && !isMac) {
    return { frameless: true, controls: "trailing", maximized: false };
  }
  return IDLE;
}

/**
 * The desktop window's own buttons, drawn by the page once the native title
 * bar is gone. A browser tab has none of these — the operating system already
 * provides them, and a fake set would close nothing.
 */
export function useDesktopChrome(): DesktopChrome & {
  command: (action: "minimize" | "maximize" | "close") => void;
} {
  const [chrome, setChrome] = useState<DesktopChrome>(initialDesktopChrome);

  useEffect(() => {
    if (!hasEmbeddedDesktopBridge()) return;
    let live = true;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    let resolvedFromServer = false;

    const clearRetry = () => {
      if (retryTimer !== null) {
        clearTimeout(retryTimer);
        retryTimer = null;
      }
    };

    const bridge = getElectronDesktopBridge();
    const unsubChrome = bridge?.onWindowChromeChange?.((snapshot) => {
      if (!live) return;
      const next = parseChromeSnapshot(snapshot);
      if (next) {
        resolvedFromServer = true;
        clearRetry();
        setChrome(next);
      }
    });

    const loadViaHttp = (attempt: number) => {
      if (!live) return;
      fetch("/api/window/chrome")
        .then((res) => (res.ok ? res.json() : null))
        .then((body: ElectronWindowChromeSnapshot | null) => {
          if (!live) return;
          const next = parseChromeSnapshot(body);
          const solo = useEventStore.getState().solo;
          const isMac = typeof navigator !== "undefined" && isMacClient(navigator.userAgent);
          const expectingElectronControls = Boolean(bridge) && !solo && !isMac;
          if (next && (!expectingElectronControls || next.frameless)) {
            resolvedFromServer = true;
            clearRetry();
            setChrome(next);
            return;
          }
          if (attempt < CHROME_RETRY_DELAYS_MS.length) {
            clearRetry();
            retryTimer = setTimeout(() => loadViaHttp(attempt + 1), CHROME_RETRY_DELAYS_MS[attempt]);
          } else if (next) {
            setChrome(next);
          }
        })
        .catch((error: unknown) => {
          if (!live) return;
          if (attempt < CHROME_RETRY_DELAYS_MS.length) {
            clearRetry();
            retryTimer = setTimeout(() => loadViaHttp(attempt + 1), CHROME_RETRY_DELAYS_MS[attempt]);
          } else {
            console.warn("Window chrome is unavailable", error);
          }
        });
    };

    if (typeof bridge?.getWindowChrome === "function") {
      void bridge
        .getWindowChrome()
        .then((snapshot) => {
          if (!live) return;
          const next = parseChromeSnapshot(snapshot);
          if (next) {
            resolvedFromServer = true;
            setChrome(next);
          } else {
            loadViaHttp(0);
          }
        })
        .catch(() => {
          if (live) loadViaHttp(0);
        });
    } else {
      loadViaHttp(0);
    }

    const onTokenReady = () => {
      if (!live || resolvedFromServer) return;
      if (typeof bridge?.getWindowChrome === "function") return;
      loadViaHttp(0);
    };
    window.addEventListener("jarvis-token-ready", onTokenReady);

    return () => {
      live = false;
      clearRetry();
      unsubChrome?.();
      window.removeEventListener("jarvis-token-ready", onTokenReady);
    };
  }, []);

  const command = useCallback((action: "minimize" | "maximize" | "close") => {
    const solo = useEventStore.getState().solo;
    const view = solo ? windowIdentity(window.location.search, useEventStore.getState().activeSection) : null;
    const applyResult = (body: { maximized?: boolean } | null | undefined) => {
      if (action !== "maximize" || !body || typeof body.maximized !== "boolean") return;
      setChrome((current) => ({ ...current, maximized: body.maximized as boolean }));
    };

    const runHttpFallback = () => {
      void fetch("/api/window/command", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action, view }),
      })
        .then((res) => (res.ok ? res.json() : null))
        .then((body: { maximized?: boolean } | null) => applyResult(body))
        .catch((error: unknown) => {
          console.warn("Window command failed", error);
        });
    };

    const bridge = getElectronDesktopBridge();
    if (typeof bridge?.windowCommand === "function") {
      void bridge
        .windowCommand(action, view)
        .then((result) => {
          const body = result as { ok?: boolean; maximized?: boolean } | null;
          if (body && body.ok === false) {
            runHttpFallback();
            return;
          }
          applyResult(body);
        })
        .catch(() => {
          runHttpFallback();
        });
      return;
    }

    runHttpFallback();
  }, []);

  return { ...chrome, command };
}

const CAPTION_BUTTON =
  "inline-flex h-8 w-10 shrink-0 items-center justify-center text-muted-foreground " +
  "transition-colors hover:bg-secondary hover:text-foreground " +
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

/** Minimize, maximize and close. Render nothing unless this window owns them. */
export function WindowControls({
  controls,
  maximized,
  onCommand,
}: {
  controls: DesktopChrome["controls"];
  maximized: boolean;
  onCommand: (action: "minimize" | "maximize" | "close") => void;
}) {
  const t = useT();
  if (controls === "none") return null;
  const MaxIcon = maximized ? Copy : Square;
  return (
    <div className="flex shrink-0 items-stretch" data-testid="window-controls" data-side={controls}>
      <button
        type="button"
        data-testid="window-minimize"
        title={t("topbar.minimize")}
        aria-label={t("topbar.minimize")}
        onClick={() => onCommand("minimize")}
        className={CAPTION_BUTTON}
      >
        <Minus aria-hidden className="h-4 w-4" />
      </button>
      <button
        type="button"
        data-testid="window-maximize"
        title={t(maximized ? "topbar.restore" : "topbar.maximize")}
        aria-label={t(maximized ? "topbar.restore" : "topbar.maximize")}
        onClick={() => onCommand("maximize")}
        className={CAPTION_BUTTON}
      >
        <MaxIcon aria-hidden className="h-3.5 w-3.5" />
      </button>
      <button
        type="button"
        data-testid="window-close"
        title={t("topbar.close")}
        aria-label={t("topbar.close")}
        onClick={() => onCommand("close")}
        className={cn(CAPTION_BUTTON, "hover:bg-destructive hover:text-destructive-foreground")}
      >
        <X aria-hidden className="h-4 w-4" />
      </button>
    </div>
  );
}
