import { clsx } from "clsx";
import { Loader2, Pause, Play, Volume2, X } from "lucide-react";

import { openCodingThread } from "@/components/agentic/threads/openCodingThread";
import { useT } from "@/i18n";
import { pauseReadAloud, resumeReadAloud, stopReadAloud, useActiveReadAloud } from "@/lib/readAloud";

/**
 * App-wide indicator in the top bar while an answer is being read aloud.
 *
 * Read-aloud playback keeps running when the person switches to other chats or
 * views. This compact pill stays reachable on every screen so they can pause,
 * resume, stop, or jump back to the thread that is speaking.
 */
export function ReadAloudBadge({ className }: { className?: string }) {
  const t = useT();
  const { phase, sessionId } = useActiveReadAloud();

  if (phase !== "loading" && phase !== "playing" && phase !== "paused") return null;

  const statusLabel = phase === "loading"
    ? t("topbar.read_aloud_loading")
    : phase === "paused"
      ? t("topbar.read_aloud_paused")
      : t("topbar.read_aloud_playing");

  const statusIcon = phase === "loading"
    ? <Loader2 aria-hidden className="h-3.5 w-3.5 shrink-0 animate-spin" />
    : <Volume2 aria-hidden className="h-3.5 w-3.5 shrink-0" />;

  const toggleLabel = phase === "paused"
    ? t("thread_turn.resume_reading")
    : t("thread_turn.pause_reading");

  return (
    <div
      role="status"
      aria-live="polite"
      data-testid="read-aloud-badge"
      data-phase={phase}
      className={clsx(
        "inline-flex h-6 items-center gap-1 rounded-md border pl-2 pr-1 text-xs font-medium transition-colors",
        phase === "playing"
          ? "border-primary/25 bg-primary/[0.12] text-primary"
          : "border-border bg-secondary/80 text-foreground",
        className,
      )}
    >
      {sessionId ? (
        <button
          type="button"
          data-testid="read-aloud-badge-open"
          onClick={() => openCodingThread(sessionId)}
          title={t("topbar.read_aloud_open_chat")}
          aria-label={t("topbar.read_aloud_open_chat")}
          className="inline-flex items-center gap-1.5 rounded hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          {statusIcon}
          <span>{statusLabel}</span>
        </button>
      ) : (
        <span className="inline-flex items-center gap-1.5">
          {statusIcon}
          <span>{statusLabel}</span>
        </span>
      )}

      {phase !== "loading" && (
        <button
          type="button"
          data-testid="read-aloud-badge-toggle"
          onClick={phase === "paused" ? resumeReadAloud : pauseReadAloud}
          title={toggleLabel}
          aria-label={toggleLabel}
          className="inline-flex h-4 w-4 items-center justify-center rounded hover:bg-foreground/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          {phase === "paused"
            ? <Play aria-hidden className="h-3 w-3 fill-current" />
            : <Pause aria-hidden className="h-3 w-3" />}
        </button>
      )}

      <button
        type="button"
        data-testid="read-aloud-badge-stop"
        onClick={stopReadAloud}
        title={t("thread_turn.stop_reading")}
        aria-label={t("thread_turn.stop_reading")}
        className="inline-flex h-4 w-4 items-center justify-center rounded hover:bg-foreground/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <X aria-hidden className="h-3 w-3" />
      </button>
    </div>
  );
}
