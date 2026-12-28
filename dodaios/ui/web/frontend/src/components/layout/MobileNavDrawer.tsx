import { useCallback, useEffect, useRef, useState } from "react";
import { RotateCw, X } from "lucide-react";

import { Sidebar } from "@/components/layout/Sidebar";
import { useRestartApp } from "@/hooks/useRestartApp";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";

const MOBILE_QUERY = "(max-width: 767px)";
const FOCUSABLE =
  'button:not([disabled]), a[href], input:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** True while the viewport is narrow enough that the desktop sidebar becomes a drawer. */
export function useMobileViewport(): boolean {
  const [mobile, setMobile] = useState(
    () => (typeof window !== "undefined" && window.matchMedia?.(MOBILE_QUERY).matches) || false,
  );
  useEffect(() => {
    const media = window.matchMedia?.(MOBILE_QUERY);
    if (!media) return;
    const update = () => setMobile(media.matches);
    media.addEventListener("change", update);
    update();
    return () => media.removeEventListener("change", update);
  }, []);
  return mobile;
}

/**
 * Slide-over navigation drawer for narrow viewports (<= 767 px).
 *
 * Traps Tab focus while open, closes on Escape / scrim / close button /
 * choosing a navigation target, and restores focus to the trigger on close.
 */
export function MobileNavDrawer({
  open,
  onClose,
  returnFocusTo,
}: {
  open: boolean;
  onClose: () => void;
  returnFocusTo?: React.RefObject<HTMLElement | null>;
}) {
  const t = useT();
  const dialogRef = useRef<HTMLDivElement>(null);
  const {
    restart,
    restarting,
    confirmArmed,
    cancelConfirm,
    forceArmed,
    buttonLabel: restartLabel,
  } = useRestartApp({ confirmBeforeRestart: true });

  const closeAndRestore = useCallback(() => {
    cancelConfirm();
    onClose();
    requestAnimationFrame(() => returnFocusTo?.current?.focus());
  }, [cancelConfirm, onClose, returnFocusTo]);

  useEffect(() => {
    if (!open) return;
    dialogRef.current?.querySelector<HTMLButtonElement>("button")?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        closeAndRestore();
        return;
      }
      if (event.key !== "Tab") return;
      const focusable = dialogRef.current?.querySelectorAll<HTMLElement>(FOCUSABLE);
      if (!focusable?.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [open, closeAndRestore]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-[130] flex" data-testid="mobile-navigation-overlay">
      <button
        type="button"
        data-testid="mobile-navigation-scrim"
        className="absolute inset-0 bg-scrim/70"
        aria-label={t("topbar.sidebar_hide")}
        onClick={closeAndRestore}
      />
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label={t("topbar.sidebar_show")}
        className="relative flex h-full w-[min(360px,calc(100vw-24px))] flex-col overflow-hidden bg-background shadow-xl"
      >
        <div className="flex h-12 shrink-0 items-center justify-between gap-2 border-b border-border px-2">
          <button
            type="button"
            data-testid="mobile-navigation-restart"
            data-armed={confirmArmed || forceArmed ? "true" : "false"}
            aria-pressed={confirmArmed || forceArmed}
            aria-label={restartLabel}
            title={t("topbar.restart_hint")}
            disabled={restarting}
            onClick={() => void restart({ failureMessage: t("topbar.restart_failed") })}
            className={cn(
              "inline-flex min-h-9 items-center gap-1.5 rounded-lg px-2.5 text-xs font-medium transition-colors",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50",
              confirmArmed || forceArmed
                ? "bg-destructive/15 text-destructive ring-1 ring-inset ring-destructive/40"
                : "text-muted-foreground hover:bg-secondary hover:text-foreground",
            )}
          >
            <RotateCw className={cn("h-3.5 w-3.5 shrink-0", restarting && "animate-spin")} aria-hidden />
            <span>{restartLabel}</span>
          </button>
          <button
            type="button"
            data-testid="mobile-navigation-close"
            className="flex h-10 w-10 items-center justify-center rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            aria-label={t("topbar.sidebar_hide")}
            onClick={closeAndRestore}
          >
            <X className="h-5 w-5" aria-hidden />
          </button>
        </div>
        <div
          className="min-h-0 flex-1"
          onClick={(event) => {
            const target = event.target;
            if (!(target instanceof Element)) return;
            const control = target.closest("button, a");
            if (control && !control.hasAttribute("aria-expanded")) {
              closeAndRestore();
            }
          }}
        >
          <Sidebar mobile />
        </div>
      </div>
    </div>
  );
}
