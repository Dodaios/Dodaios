import { useCallback, useEffect, useRef, useState } from "react";
import { Download } from "lucide-react";
import { clsx } from "clsx";

import { useEventStore } from "@/store/events";
import {
  fetchUpdateProgress,
  useUpdate,
  type UpdateProgress,
} from "@/hooks/useUpdate";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { openExternalUrl } from "@/lib/openExternal";

const CONFIRM_TIMEOUT_MS = 4000;

const CHROME_BUTTON =
  "inline-flex h-8 shrink-0 items-center gap-2 rounded-md text-base font-medium " +
  "transition-[background-color,color,transform] duration-150 " +
  "motion-safe:active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 " +
  "focus-visible:ring-ring disabled:cursor-default disabled:opacity-70";

const CHROME_QUIET = "text-muted-foreground hover:bg-secondary hover:text-foreground";
const CHROME_ARMED = "bg-warning text-background";

// The restart can fail transiently right after an apply (the backend is busy,
// the desktop shell still warming) — retry briefly before giving up honestly.
const RESTART_ATTEMPTS = 3;
const RESTART_RETRY_MS = 1500;

const wait = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

// Fast enough that a 400 MB download visibly moves, slow enough to be free:
// the endpoint only copies a dict.
const PROGRESS_POLL_MS = 400;

const NOTIFIED_UPDATE_KEY = "jarvis.update.notified";

function readNotifiedUpdate(): string | null {
  try {
    return window.localStorage.getItem(NOTIFIED_UPDATE_KEY);
  } catch {
    return null;
  }
}

function rememberNotifiedUpdate(key: string): void {
  try {
    window.localStorage.setItem(NOTIFIED_UPDATE_KEY, key);
  } catch {
    /* private mode / blocked storage */
  }
}

function withDetail(message: string, detail: string | null): string {
  const trimmed = (detail ?? "").trim();
  if (!trimmed) return message;
  return `${message} (${trimmed.slice(0, 180)})`;
}

function plainNotes(notes: string): string {
  return notes
    .replace(/\r\n/g, "\n")
    .split("\n")
    .map((line) =>
      line
        .replace(/^\s{0,3}#{1,6}\s+/, "")
        .replace(/^\s*[-*+]\s+/, "• ")
        .replace(/\*\*(.+?)\*\*/g, "$1")
        .replace(/`([^`]+)`/g, "$1"),
    )
    .join("\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim()
    .slice(0, 800);
}

const RING_RADIUS = 6.5;
const RING_LENGTH = 2 * Math.PI * RING_RADIUS;

function ProgressRing({ percent, spinning }: { percent: number; spinning: boolean }) {
  const clamped = Math.min(100, Math.max(0, percent));
  return (
    <svg
      aria-hidden
      viewBox="0 0 16 16"
      className={cn("h-4 w-4 -rotate-90", spinning && "animate-spin")}
    >
      <circle
        cx="8"
        cy="8"
        r={RING_RADIUS}
        fill="none"
        strokeWidth="2"
        className="stroke-border-strong"
      />
      <circle
        cx="8"
        cy="8"
        r={RING_RADIUS}
        fill="none"
        strokeWidth="2"
        strokeLinecap="round"
        className="stroke-accent transition-[stroke-dashoffset] duration-300 ease-out"
        strokeDasharray={RING_LENGTH}
        strokeDashoffset={RING_LENGTH * (1 - clamped / 100)}
      />
    </svg>
  );
}

/**
 * The update entry point — kept in its own module so `Sidebar.tsx` can lazy-load
 * it without pulling all update/restart/release-note logic into `TopBar.tsx` and
 * the startup entry chunk.
 */
export function UpdateButton({ placement = "titlebar" }: { placement?: "titlebar" | "sidebar" } = {}) {
  const inSidebar = placement === "sidebar";
  const t = useT();
  const pushToast = useEventStore((s) => s.pushToast);
  const { status, refresh } = useUpdate();
  const [checking, setChecking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [forceArmed, setForceArmed] = useState(false);
  const [open, setOpen] = useState(false);
  const [progress, setProgress] = useState<UpdateProgress | null>(null);
  const [restarting, setRestarting] = useState(false);
  const resetTimer = useRef<number | null>(null);
  const rollbackNotified = useRef<string | null>(null);
  const rootRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!busy) return;
    let live = true;
    const tick = async () => {
      const next = await fetchUpdateProgress();
      if (live && next) setProgress(next);
    };
    void tick();
    const id = window.setInterval(() => void tick(), PROGRESS_POLL_MS);
    return () => {
      live = false;
      window.clearInterval(id);
    };
  }, [busy]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      const root = rootRef.current;
      if (root && event.target instanceof Node && root.contains(event.target)) return;
      setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  const clearResetTimer = useCallback(() => {
    if (resetTimer.current !== null) {
      clearTimeout(resetTimer.current);
      resetTimer.current = null;
    }
  }, []);
  useEffect(() => clearResetTimer, [clearResetTimer]);

  const lastResult = status?.last_result;
  const lastFailure = lastResult && !lastResult.ok
    ? t(lastResult.rolled_back ? "topbar.update_rolled_back" : "topbar.update_rollback_incomplete")
    : null;
  const failureDetail = lastResult?.failure_stage
    ? t(`topbar.update_failure_${lastResult.failure_stage}`)
    : null;
  const failureNotice = lastFailure && (
    <div className="mt-2 text-micro leading-relaxed text-warning">
      <p>{lastFailure}</p>
      {failureDetail && <p>{failureDetail}</p>}
    </div>
  );
  useEffect(() => {
    if (!lastResult) return;
    const key = `${lastResult.ok ? "ok" : "fail"}:${lastResult.completed_at ?? "unknown"}`;
    if (rollbackNotified.current === key) return;
    if (readNotifiedUpdate() === key) return;
    rollbackNotified.current = key;
    rememberNotifiedUpdate(key);
    if (lastResult.ok) {
      pushToast(
        "success",
        fill(t("topbar.update_installed"), { version: status?.current ?? "" }),
      );
    } else if (lastFailure) {
      pushToast("warning", lastFailure);
    }
  }, [lastResult, lastFailure, pushToast, status?.current, t]);

  const idle = !status?.managed || (!status.update_available && !status.pending_update);
  if (idle && !inSidebar) return null;
  if (idle) {
    const managed = Boolean(status?.managed);
    const idleTitle = t(lastFailure ? "topbar.update_failed" : "topbar.update_up_to_date");
    const checkNow = async () => {
      if (checking) return;
      setChecking(true);
      try {
        await refresh(true);
      } finally {
        setChecking(false);
      }
    };
    return (
      <div ref={rootRef} className="relative">
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          aria-label={idleTitle}
          title={idleTitle}
          aria-haspopup="dialog"
          aria-expanded={open}
          data-testid="update-button"
          data-state="idle"
          className={clsx(
            "relative flex h-8 w-8 shrink-0 items-center justify-center rounded-md transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            open ? "bg-secondary text-foreground" : "text-muted-foreground hover:bg-secondary hover:text-foreground",
          )}
        >
          <Download aria-hidden strokeWidth={1.75} className="h-4 w-4" />
        </button>
        {open && (
          <div
            role="dialog"
            aria-label={idleTitle}
            data-testid="update-panel"
            className="absolute bottom-full left-0 z-50 mb-2 w-64 rounded-lg bg-popover p-3 text-left shadow-float"
          >
            <div className="text-meta font-semibold text-foreground-strong">{idleTitle}</div>
            {status?.current && (
              <div className="mt-0.5 text-micro text-muted-foreground">
                {fill(t("topbar.update_current_version"), { version: status.current })}
              </div>
            )}
            {failureNotice}
            {managed ? (
              <button
                type="button"
                onClick={() => void checkNow()}
                disabled={checking}
                data-testid="update-check-now"
                className="mt-3 h-7 rounded-md bg-secondary px-2.5 text-micro font-medium text-foreground transition-colors hover:bg-secondary/80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
              >
                {checking ? t("topbar.update_checking") : t("topbar.update_check_now")}
              </button>
            ) : (
              <div className="mt-2 text-micro leading-relaxed text-muted-foreground">
                {t("topbar.update_unmanaged")}
              </div>
            )}
          </div>
        )}
      </div>
    );
  }
  const hasOffer = Boolean(status?.update_available);
  if (!status) return null;
  const shownVersion = status.latest ?? status.pending_update?.version ?? null;

  function armForce(count: number) {
    setBusy(false);
    setProgress(null);
    setForceArmed(true);
    setOpen(true);
    clearResetTimer();
    resetTimer.current = window.setTimeout(() => {
      setForceArmed(false);
      resetTimer.current = null;
    }, CONFIRM_TIMEOUT_MS);
    pushToast("warning", `${count} ${t("topbar.restart_missions_running")}`);
  }

  async function run(force: boolean) {
    clearResetTimer();
    setBusy(true);
    setRestarting(false);
    setProgress(null);

    try {
      const applyRes = await fetch(
        force ? "/api/update/apply?force=true" : "/api/update/apply",
        { method: "POST" },
      );
      const applyBody = (await applyRes.json().catch(() => ({}))) as {
        detail?: unknown;
        restart_required?: boolean;
        quitting?: boolean;
        handover?: string | null;
        deps_warning?: string | null;
        desktop_integration_warning?: string | null;
      };
      const missionGuard = applyBody.detail as
        | { error?: string; missions?: unknown[] }
        | undefined;
      if (applyRes.status === 409 && missionGuard?.error === "missions_running") {
        armForce(missionGuard.missions?.length ?? 0);
        return;
      }
      if (!applyRes.ok) {
        setBusy(false);
        setProgress(null);
        setForceArmed(false);
        pushToast(
          "error",
          withDetail(
            t("topbar.update_failed"),
            typeof applyBody.detail === "string"
              ? applyBody.detail
              : `HTTP ${applyRes.status}`,
          ),
        );
        return;
      }
      if (applyBody.deps_warning) {
        pushToast("warning", t("topbar.update_deps_warning"));
      }
      if (applyBody.desktop_integration_warning) {
        pushToast("warning", t("topbar.update_desktop_warning"));
      }
      if (applyBody.restart_required === false && applyBody.quitting === false) {
        setBusy(false);
        setProgress(null);
        setForceArmed(false);
        pushToast(
          "warning",
          withDetail(t("topbar.update_staged_restart_failed"), applyBody.handover ?? null),
        );
        return;
      }
      if (applyBody.restart_required === false) {
        setRestarting(true);
        pushToast("info", t("topbar.update_restarting"));
        return;
      }
    } catch {
      setBusy(false);
      setProgress(null);
      setForceArmed(false);
      pushToast(
        "error",
        withDetail(t("topbar.update_failed"), t("topbar.update_network_error")),
      );
      return;
    }

    let restartDetail: string | null = null;
    for (let attempt = 0; attempt < RESTART_ATTEMPTS; attempt++) {
      if (attempt > 0) await wait(RESTART_RETRY_MS);
      try {
        const url = force
          ? "/api/settings/restart-app?force=true"
          : "/api/settings/restart-app";
        const restartRes = await fetch(url, { method: "POST" });
        if (restartRes.status === 409) {
          let count = 0;
          try {
            const body = await restartRes.json();
            count = body?.detail?.missions?.length ?? 0;
          } catch {
            /* malformed body — still arm the override */
          }
          armForce(count);
          return;
        }
        if (restartRes.ok) {
          setRestarting(true);
          pushToast("info", t("topbar.update_restarting"));
          return;
        }
        const body = (await restartRes.json().catch(() => ({}))) as {
          detail?: unknown;
        };
        restartDetail =
          typeof body.detail === "string"
            ? body.detail
            : `HTTP ${restartRes.status}`;
      } catch {
        restartDetail = t("topbar.update_network_error");
      }
    }
    setBusy(false);
    setRestarting(false);
    setProgress(null);
    setForceArmed(false);
    pushToast(
      "warning",
      withDetail(t("topbar.update_staged_restart_failed"), restartDetail),
    );
  }

  function onInstall() {
    if (busy) return;
    void run(forceArmed);
  }

  const percent = restarting ? 100 : (progress?.percent ?? 0);
  const busyLabel = restarting
    ? t("topbar.update_restarting")
    : fill(t("topbar.updating_percent"), { percent });
  const title = hasOffer ? t("topbar.update_available") : t("topbar.update_finish_restart");
  const buttonLabel = busy
    ? busyLabel
    : shownVersion
      ? `${title} · v${shownVersion}`
      : title;
  const actionLabel = forceArmed
    ? t("topbar.restart_force")
    : hasOffer
      ? t("topbar.update_now")
      : t("topbar.update_finish_restart");
  const notes = status.notes ? plainNotes(status.notes) : "";
  const blockedKey = status.blocked_code ? `topbar.update_blocked_${status.blocked_code}` : null;
  const blockedTranslated = blockedKey ? t(blockedKey) : null;
  const blocked = hasOffer
    ? (blockedTranslated && blockedTranslated !== blockedKey
        ? blockedTranslated
        : (status.blocked_reason ?? null))
    : null;

  return (
    <div ref={rootRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        title={busy ? (progress?.detail ?? busyLabel) : buttonLabel}
        aria-label={buttonLabel}
        aria-haspopup="dialog"
        aria-expanded={open}
        data-testid="update-button"
        role={busy ? "progressbar" : undefined}
        aria-valuemin={busy ? 0 : undefined}
        aria-valuemax={busy ? 100 : undefined}
        aria-valuenow={busy ? percent : undefined}
        className={clsx(
          inSidebar
            ? "relative flex h-8 w-8 shrink-0 items-center justify-center rounded-md transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            : clsx(CHROME_BUTTON, "relative w-8 justify-center px-0"),
          open ? "bg-secondary text-foreground" : inSidebar ? "text-accent hover:bg-secondary" : CHROME_QUIET,
        )}
      >
        {busy ? (
          <ProgressRing percent={percent} spinning={restarting} />
        ) : (
          <>
            <Download aria-hidden className="h-4 w-4" />
            <span
              aria-hidden
              data-testid="update-dot"
              className="absolute right-1.5 top-1.5 h-1.5 w-1.5 rounded-full bg-accent"
            />
          </>
        )}
      </button>
      {open && (
        <div
          role="dialog"
          aria-label={title}
          data-testid="update-panel"
          className={clsx(
            "absolute z-50 w-72 rounded-lg bg-popover p-3 text-left shadow-float",
            inSidebar ? "bottom-full left-0 mb-2" : "right-0 top-full mt-1.5",
          )}
        >
          <div className="flex items-baseline justify-between gap-3">
            <span className="text-meta font-semibold text-foreground-strong">
              {busy ? busyLabel : title}
            </span>
            {shownVersion && (
              <span className="shrink-0 text-micro tabular-nums text-muted-foreground">
                v{shownVersion}
              </span>
            )}
          </div>
          {busy ? (
            <>
              <div className="mt-2.5 h-1 overflow-hidden rounded-full bg-secondary">
                <div
                  aria-hidden
                  data-testid="update-progress-fill"
                  className="h-full rounded-full bg-accent transition-[width] duration-300 ease-out"
                  style={{ width: `${percent}%` }}
                />
              </div>
              {progress?.detail && !restarting && (
                <div className="mt-1.5 truncate text-micro tabular-nums text-muted-foreground">
                  {progress.detail}
                </div>
              )}
            </>
          ) : (
            <>
              <div className="mt-0.5 text-micro text-muted-foreground">
                {fill(t("topbar.update_current_version"), { version: status.current })}
              </div>
              {failureNotice}
              {notes && (
                <div className="mt-2.5 max-h-48 overflow-y-auto whitespace-pre-wrap border-t border-border pt-2.5 text-micro leading-relaxed text-muted-foreground">
                  {notes}
                </div>
              )}
              {blocked && (
                <div
                  data-testid="update-blocked"
                  className="mt-2.5 border-t border-border pt-2.5 text-micro leading-relaxed text-warning"
                >
                  {blocked}
                </div>
              )}
              <div className="mt-3 flex flex-wrap items-center justify-between gap-x-2 gap-y-2">
                {!blocked && (
                  <span className="min-w-0 text-micro text-muted-foreground">
                    {t("topbar.update_restart_note")}
                  </span>
                )}
                <div className="ml-auto flex shrink-0 items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => setOpen(false)}
                    className="h-7 rounded-md px-2.5 text-micro font-medium text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    {t("topbar.update_later")}
                  </button>
                  {blocked ? (
                    status.release_url && (
                      <button
                        type="button"
                        onClick={() => void openExternalUrl(status.release_url!)}
                        data-testid="update-open-release"
                        className="h-7 rounded-md bg-primary px-2.5 text-micro font-medium text-primary-foreground transition-colors hover:bg-primary/90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                      >
                        {t("topbar.update_open_release")}
                      </button>
                    )
                  ) : (
                    <button
                      type="button"
                      onClick={onInstall}
                      data-testid="update-install"
                      className={clsx(
                        "h-7 rounded-md px-2.5 text-micro font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                        forceArmed
                          ? CHROME_ARMED
                          : "bg-primary text-primary-foreground hover:bg-primary/90",
                      )}
                    >
                      {actionLabel}
                    </button>
                  )}
                </div>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}
