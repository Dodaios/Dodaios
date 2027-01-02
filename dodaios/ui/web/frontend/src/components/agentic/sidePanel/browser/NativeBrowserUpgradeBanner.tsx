/**
 * In-app upgrade & 1-click restart banner shown inside the legacy pywebview
 * fallback browser tab when Dodaios Desktop has not yet switched into its
 * native Electron `WebContentsView` shell.
 *
 * Hidden automatically when already running in Electron, in a plain web
 * browser tab, or on a headless host.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { Loader2, RefreshCw, Sparkles, X } from "lucide-react";
import { useT } from "@/i18n";
import { useRestartApp } from "@/hooks/useRestartApp";
import { hasElectronBrowserBridge } from "@/lib/electronBrowser";
import { hasEmbeddedDesktopBridge } from "@/lib/embeddedDesktop";

export interface BrowserShellRuntimeStatus {
  engine: string;
  electron_available: boolean;
  electron_path: string;
  electron_version: string;
  shell_source_ready: boolean;
  running: boolean;
  percent: number;
  detail: string;
  error: string;
}

interface ShellStatusResponse {
  ok: boolean;
  active_shell?: string;
  native_webcontents?: boolean;
  runtime?: Partial<BrowserShellRuntimeStatus>;
}

const POLL_INTERVAL_MS = 1200;

function parseRuntime(raw: Partial<BrowserShellRuntimeStatus> | undefined): BrowserShellRuntimeStatus | null {
  if (!raw || typeof raw !== "object") return null;
  if (raw.shell_source_ready === false) return null;
  return {
    engine: typeof raw.engine === "string" ? raw.engine : "pywebview",
    electron_available: Boolean(raw.electron_available),
    electron_path: typeof raw.electron_path === "string" ? raw.electron_path : "",
    electron_version: typeof raw.electron_version === "string" ? raw.electron_version : "",
    shell_source_ready: true,
    running: Boolean(raw.running),
    percent: typeof raw.percent === "number" && Number.isFinite(raw.percent)
      ? Math.max(0, Math.min(100, Math.round(raw.percent)))
      : 0,
    detail: typeof raw.detail === "string" ? raw.detail : "",
    error: typeof raw.error === "string" ? raw.error : "",
  };
}

export function NativeBrowserUpgradeBanner() {
  const t = useT();
  const { restart, restarting, forceArmed, buttonLabel } = useRestartApp();
  const eligible = hasEmbeddedDesktopBridge() && !hasElectronBrowserBridge();
  const [runtime, setRuntime] = useState<BrowserShellRuntimeStatus | null>(null);
  const [starting, setStarting] = useState(false);
  const [dismissed, setDismissed] = useState(false);
  const prevAvailableRef = useRef(false);

  const pollStatus = useCallback(async (signal?: AbortSignal): Promise<BrowserShellRuntimeStatus | null> => {
    if (typeof fetch !== "function") return null;
    try {
      const res = await fetch("/api/ide-browser/shell", { signal });
      if (!res || !res.ok) return null;
      const body = (await res.json()) as ShellStatusResponse | null;
      if (!body || !body.ok || body.native_webcontents || body.active_shell !== "pywebview") {
        return null;
      }
      return parseRuntime(body.runtime);
    } catch {
      return null;
    }
  }, []);

  useEffect(() => {
    if (!eligible) return undefined;
    let alive = true;
    const controller = new AbortController();
    void pollStatus(controller.signal).then((next) => {
      if (!alive || !next) return;
      prevAvailableRef.current = next.electron_available;
      setRuntime(next);
    });
    return () => {
      alive = false;
      controller.abort();
    };
  }, [eligible, pollStatus]);

  useEffect(() => {
    if (!eligible || !runtime?.running) return undefined;
    let alive = true;
    const timer = window.setInterval(() => {
      void pollStatus().then((next) => {
        if (!alive || !next) return;
        if (!prevAvailableRef.current && next.electron_available) {
          setDismissed(false);
        }
        prevAvailableRef.current = next.electron_available;
        setRuntime(next);
      });
    }, POLL_INTERVAL_MS);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [eligible, runtime?.running, pollStatus]);

  const handleEnable = async () => {
    if (starting || typeof fetch !== "function") return;
    setStarting(true);
    try {
      const res = await fetch("/api/ide-browser/shell/install", { method: "POST" });
      if (res && res.ok) {
        const body = (await res.json()) as { runtime?: Partial<BrowserShellRuntimeStatus> } | null;
        const next = parseRuntime(body?.runtime);
        if (next) setRuntime(next);
      }
    } catch {
      // Next poll or retry will surface the latest runtime status.
    } finally {
      setStarting(false);
    }
  };

  if (!eligible || !runtime || dismissed) {
    return null;
  }

  const ready = runtime.electron_available && !runtime.running;
  const installing = runtime.running || starting;
  const restartLabel = restarting || forceArmed
    ? buttonLabel
    : t("ide_side_panel.browser.upgrade.restart_now");

  return (
    <div
      data-testid="native-browser-upgrade-banner"
      data-state={ready ? "ready" : installing ? "installing" : "available"}
      className={`shrink-0 border-b px-3 py-2 text-xs ${
        ready
          ? "border-primary/30 bg-primary/10 text-foreground"
          : "border-border/70 bg-muted/50 text-foreground"
      }`}
    >
      <div className="flex items-center gap-2">
        {installing ? (
          <Loader2 size={14} className="shrink-0 animate-spin text-primary" aria-hidden />
        ) : (
          <Sparkles size={14} className="shrink-0 text-primary" aria-hidden />
        )}
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2 font-medium">
            <span className="truncate">
              {ready
                ? t("ide_side_panel.browser.upgrade.ready_title")
                : installing
                  ? t("ide_side_panel.browser.upgrade.installing")
                  : t("ide_side_panel.browser.upgrade.available_title")}
            </span>
            {installing && (
              <span className="shrink-0 tabular-nums text-muted-foreground">{runtime.percent}%</span>
            )}
          </div>
          {ready ? (
            <p className="truncate text-[11px] text-muted-foreground">
              {t("ide_side_panel.browser.upgrade.ready_hint")}
            </p>
          ) : installing ? (
            runtime.detail && (
              <p className="truncate text-[11px] text-muted-foreground">{runtime.detail}</p>
            )
          ) : (
            <p className="truncate text-[11px] text-muted-foreground">
              {runtime.error || t("ide_side_panel.browser.upgrade.available_hint")}
            </p>
          )}
        </div>

        {ready ? (
          <button
            type="button"
            data-testid="native-browser-upgrade-restart"
            disabled={restarting}
            onClick={() => void restart()}
            className="inline-flex shrink-0 items-center gap-1.5 rounded-md bg-primary px-2.5 py-1 text-xs font-medium text-primary-foreground transition-opacity hover:opacity-90 disabled:opacity-50"
          >
            <RefreshCw size={12} className={restarting ? "animate-spin" : undefined} aria-hidden />
            {restartLabel}
          </button>
        ) : !installing ? (
          <button
            type="button"
            data-testid="native-browser-upgrade-enable"
            onClick={() => void handleEnable()}
            className="inline-flex shrink-0 items-center gap-1 rounded-md bg-primary px-2.5 py-1 text-xs font-medium text-primary-foreground transition-opacity hover:opacity-90"
          >
            {t("ide_side_panel.browser.upgrade.enable")}
          </button>
        ) : null}

        {!installing && (
          <button
            type="button"
            aria-label={t("ide_side_panel.browser.upgrade.dismiss")}
            onClick={() => setDismissed(true)}
            className="shrink-0 rounded p-1 text-muted-foreground hover:bg-secondary hover:text-foreground"
          >
            <X size={13} />
          </button>
        )}
      </div>

      {installing && (
        <div className="mt-1.5 h-1 w-full overflow-hidden rounded-full bg-secondary">
          <div
            className="h-full rounded-full bg-primary transition-[width] duration-300"
            style={{ width: `${Math.max(4, runtime.percent)}%` }}
          />
        </div>
      )}
    </div>
  );
}
