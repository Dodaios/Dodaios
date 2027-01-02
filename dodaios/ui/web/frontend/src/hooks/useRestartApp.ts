import { useCallback, useEffect, useRef, useState } from "react";

import { useT } from "@/i18n";
import { useEventStore } from "@/store/events";

/** Options of one `restart()` call. */
export interface RestartOptions {
  /** Shown instead of the raw error when the restart could not be started. */
  failureMessage?: string;
}

/** Hook-level options for `useRestartApp`. */
export interface UseRestartAppOptions {
  /**
   * Require a second tap/click before posting `/api/settings/restart-app`.
   * Used on touch/mobile surfaces so an accidental tap never drops the app.
   */
  confirmBeforeRestart?: boolean;
  /** Milliseconds before an unconfirmed arm resets automatically. */
  confirmWindowMs?: number;
}

const DEFAULT_CONFIRM_WINDOW_MS = 6000;

/**
 * The app restart a setting needs when it cannot apply live (a bar
 * <-> orb-window overlay switch, BUG-031), or a two-tap guarded restart on
 * narrow/mobile viewports (`confirmBeforeRestart: true`). Shared by the
 * display-style picker, the My Pets page and the mobile navigation drawer so
 * every surface behaves the same.
 *
 * `POST /api/settings/restart-app` answers 409 while missions are running,
 * because a restart would kill them. That arms `forceArmed`; the next call
 * resends with `?force=true`. On success the window goes away, so
 * `restarting` is never cleared there.
 */
export function useRestartApp(hookOptions: UseRestartAppOptions = {}) {
  const {
    confirmBeforeRestart = false,
    confirmWindowMs = DEFAULT_CONFIRM_WINDOW_MS,
  } = hookOptions;
  const t = useT();
  const pushToast = useEventStore((s) => s.pushToast);
  const [restarting, setRestarting] = useState(false);
  const [confirmArmed, setConfirmArmed] = useState(false);
  const [forceArmed, setForceArmed] = useState(false);
  const confirmTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const clearConfirmTimer = useCallback(() => {
    if (confirmTimerRef.current !== null) {
      clearTimeout(confirmTimerRef.current);
      confirmTimerRef.current = null;
    }
  }, []);

  const cancelConfirm = useCallback(() => {
    clearConfirmTimer();
    setConfirmArmed(false);
  }, [clearConfirmTimer]);

  useEffect(() => clearConfirmTimer, [clearConfirmTimer]);

  const restart = useCallback(async (options?: RestartOptions) => {
    if (restarting) return;
    if (confirmBeforeRestart && !confirmArmed && !forceArmed) {
      clearConfirmTimer();
      setConfirmArmed(true);
      confirmTimerRef.current = setTimeout(() => {
        confirmTimerRef.current = null;
        setConfirmArmed(false);
      }, confirmWindowMs);
      return;
    }
    clearConfirmTimer();
    setConfirmArmed(false);
    setRestarting(true);
    try {
      const url = forceArmed
        ? "/api/settings/restart-app?force=true"
        : "/api/settings/restart-app";
      const res = await fetch(url, { method: "POST" });
      if (res.status === 409) {
        // Live missions would be killed — surface the count and arm a force
        // restart instead of killing them silently.
        let count = 0;
        try {
          const body = await res.json();
          count = body?.detail?.missions?.length ?? 0;
        } catch {
          /* malformed body — still arm the override */
        }
        setRestarting(false);
        setForceArmed(true);
        pushToast("warning", `${count} ${t("topbar.restart_missions_running")}`);
        return;
      }
      if (!res.ok) throw new Error(`restart-failed:${res.status}`);
      pushToast("info", t("taskbar_view.restarting"));
    } catch (e) {
      setRestarting(false);
      pushToast("error", options?.failureMessage ?? (e as Error).message);
    }
  }, [
    clearConfirmTimer,
    confirmArmed,
    confirmBeforeRestart,
    confirmWindowMs,
    forceArmed,
    pushToast,
    restarting,
    t,
  ]);

  const buttonLabel = restarting
    ? t("taskbar_view.restarting")
    : forceArmed
      ? t("topbar.restart_force")
      : confirmArmed
        ? t("topbar.restart_confirm")
        : confirmBeforeRestart
          ? t("topbar.restart")
          : t("taskbar_view.restart_now");

  return { restart, restarting, confirmArmed, cancelConfirm, forceArmed, buttonLabel };
}
