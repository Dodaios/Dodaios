/**
 * Copying a thread message, as a button under it and as right-click entries
 * on it (see lib/contextActions.ts).
 */
import { useEffect, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { Check, Copy, GitFork, Loader2, Pause, Play, RotateCcw, Square, Volume2, VolumeX, X } from "lucide-react";

import { fill, useT } from "@/i18n";
import { fetchSessionCheckpoints, revertSessionCheckpoint, type RevertCheckpointResult } from "@/lib/checkpointApi";
import { robustCopy } from "@/lib/clipboard";
import { readAloudPhase, stopReadAloud, toggleReadAloud, useReadAloud } from "@/lib/readAloud";
import { cn } from "@/lib/utils";
import { useContextActions } from "@/hooks/useContextActions";
import { useEventStore } from "@/store/events";

/** For a right-click entry: a refused clipboard surfaces as the menu's error toast. */
async function copyOrThrow(text: string): Promise<void> {
  if (!(await robustCopy(text))) throw new Error("clipboard refused the text");
}

export function CopyButton({ text, label }: { text: string; label: string }) {
  const [done, setDone] = useState(false);
  return <button type="button" aria-label={label} title={label}
    onClick={() => { void robustCopy(text).then(() => { setDone(true); window.setTimeout(() => setDone(false), 1200); }); }}
    className="rounded p-1 text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
    {done ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
  </button>;
}

/**
 * Reads the answer aloud with the person's own voice; clicking while playing
 * pauses at the current spot and clicking again resumes from there instead of
 * starting over. Playback keeps running when switching to other chats or views
 * and can be paused, resumed, or stopped from the top bar.
 */
export function ReadAloudButton({ id, text, sessionId }: { id: string; text: string; sessionId?: string | null }) {
  const t = useT();
  const { phase, error } = useReadAloud(id);
  const active = phase === "loading" || phase === "playing" || phase === "paused";
  const label = phase === "error" ? fill(t("thread_turn.read_aloud_failed"), { error })
    : phase === "loading" ? t("thread_turn.stop_reading")
      : phase === "playing" ? t("thread_turn.pause_reading")
        : phase === "paused" ? t("thread_turn.resume_reading")
          : t("thread_turn.read_aloud");
  return <button type="button" aria-label={label} title={label} aria-pressed={active} data-testid="thread-read-aloud" data-phase={phase ?? "idle"}
    onClick={() => { void toggleReadAloud(id, text, { sessionId }); }}
    className={cn("rounded p-1 hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
      phase === "error" ? "text-destructive" : active ? "text-foreground" : "text-muted-foreground")}>
    {phase === "loading" ? <Loader2 className="h-3.5 w-3.5 animate-spin" />
      : phase === "playing" ? <Pause className="h-3.5 w-3.5" />
        : phase === "paused" ? <Play className="h-3.5 w-3.5 fill-current" />
          : phase === "error" ? <VolumeX className="h-3.5 w-3.5" />
            : <Volume2 className="h-3.5 w-3.5" />}
  </button>;
}

/**
 * Forks the conversation at this finished turn into a new coding thread in
 * the sidebar. Shows a spinner while the fork is created and stays disabled
 * while a turn or another fork is in flight.
 */
export function ForkButton({ onFork, disabled }: { onFork: () => Promise<void> | void; disabled?: boolean }) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const label = busy ? t("thread_turn.forking_chat") : t("thread_turn.fork_chat");
  const run = async () => {
    if (busy || disabled) return;
    setBusy(true);
    try {
      await onFork();
    } finally {
      setBusy(false);
    }
  };
  return <button type="button" aria-label={label} title={label} aria-busy={busy || undefined}
    disabled={disabled || busy} data-testid="thread-fork-turn"
    onClick={() => { void run(); }}
    className="rounded p-1 text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default disabled:opacity-40 disabled:hover:bg-transparent">
    {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <GitFork className="h-3.5 w-3.5" />}
  </button>;
}

/**
 * Reverts the conversation (and optionally workspace files) back to a turn's
 * saved git checkpoint, after a confirmation dialog showing how many files
 * would change.
 */
export function RevertTurnButton({
  turnId,
  sessionId,
  filesChanged,
  disabled,
  onReverted,
}: {
  turnId: string;
  sessionId: string;
  filesChanged: number;
  disabled?: boolean;
  onReverted?: (result: RevertCheckpointResult) => void;
}) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [restoreCode, setRestoreCode] = useState(true);
  const [busy, setBusy] = useState(false);
  const [loadingDiff, setLoadingDiff] = useState(false);
  const [filesToRestore, setFilesToRestore] = useState<string[] | null>(null);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoadingDiff(true);
    setFilesToRestore(null);
    void fetchSessionCheckpoints(sessionId)
      .then((rows) => {
        if (cancelled) return;
        const match = rows.find((row) => row.turn_id === turnId);
        setFilesToRestore(match ? match.files_to_restore : []);
      })
      .catch(() => {
        if (!cancelled) setFilesToRestore(null);
      })
      .finally(() => {
        if (!cancelled) setLoadingDiff(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, sessionId, turnId]);

  const fileCount = filesToRestore !== null ? filesToRestore.length : filesChanged;
  const label = t("thread_turn.revert_turn");

  const handleConfirm = async () => {
    if (busy) return;
    setBusy(true);
    try {
      const result = await revertSessionCheckpoint(sessionId, turnId, restoreCode);
      const toastMsg = result.restore_code
        ? result.restored_count > 0
          ? fill(t("thread_turn.reverted_with_files"), { count: String(result.restored_count) })
          : t("thread_turn.reverted_code_unchanged")
        : t("thread_turn.reverted_chat_only");
      useEventStore.getState().pushToast("success", toastMsg);
      setOpen(false);
      onReverted?.(result);
    } catch (error) {
      useEventStore.getState().pushToast("error", error instanceof Error ? error.message : String(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog.Root
      open={open}
      onOpenChange={(next) => {
        if (!busy) {
          setOpen(next);
          if (next) setRestoreCode(true);
        }
      }}
    >
      <Dialog.Trigger asChild>
        <button
          type="button"
          aria-label={label}
          title={label}
          disabled={disabled}
          data-testid="thread-revert-turn"
          className="rounded p-1 text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default disabled:opacity-40 disabled:hover:bg-transparent"
        >
          <RotateCcw className="h-3.5 w-3.5" />
        </button>
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-black/50 backdrop-blur-[1px]" />
        <Dialog.Content
          data-testid="revert-checkpoint-dialog"
          className="fixed left-1/2 top-1/2 z-50 w-[min(420px,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 rounded-xl border border-border bg-popover p-5 text-popover-foreground shadow-float focus:outline-none"
        >
          <div className="flex items-start justify-between gap-3">
            <Dialog.Title className="text-base font-semibold text-foreground-strong">
              {t("thread_turn.revert_title")}
            </Dialog.Title>
            <Dialog.Close asChild>
              <button
                type="button"
                aria-label={t("thread_turn.revert_cancel")}
                disabled={busy}
                className="rounded p-1 text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <X className="h-4 w-4" />
              </button>
            </Dialog.Close>
          </div>
          <Dialog.Description className="mt-2 text-sm text-muted-foreground">
            {loadingDiff
              ? t("thread_turn.revert_checking_files")
              : restoreCode
                ? fileCount > 0
                  ? fill(t("thread_turn.revert_files_summary"), { count: String(fileCount) })
                  : t("thread_turn.revert_no_file_changes")
                : t("thread_turn.revert_chat_only_hint")}
          </Dialog.Description>
          {restoreCode && filesToRestore && filesToRestore.length > 0 && (
            <ul className="mt-2.5 max-h-28 space-y-0.5 overflow-y-auto rounded-lg border border-border/70 bg-secondary/40 px-2.5 py-2 font-mono text-xs text-muted-foreground">
              {filesToRestore.slice(0, 6).map((path) => (
                <li key={path} className="truncate">{path}</li>
              ))}
              {filesToRestore.length > 6 && (
                <li className="text-faint-foreground">
                  {fill(t("thread_turn.revert_more_files"), { count: String(filesToRestore.length - 6) })}
                </li>
              )}
            </ul>
          )}
          <label className="mt-4 flex cursor-pointer items-start gap-2.5 rounded-lg border border-border/70 bg-secondary/30 px-3 py-2.5 text-sm">
            <input
              type="checkbox"
              checked={restoreCode}
              disabled={busy}
              data-testid="revert-restore-code-checkbox"
              onChange={(event) => setRestoreCode(event.target.checked)}
              className="mt-0.5 h-4 w-4 rounded border-border accent-accent"
            />
            <span className="min-w-0 flex-1">
              <span className="block font-medium text-foreground">{t("thread_turn.revert_restore_files")}</span>
              <span className="mt-0.5 block text-xs text-muted-foreground">
                {t("thread_turn.revert_safety_note")}
              </span>
            </span>
          </label>
          <div className="mt-5 flex items-center justify-end gap-2">
            <Dialog.Close asChild>
              <button
                type="button"
                disabled={busy}
                className="rounded-lg border border-border px-3 py-1.5 text-sm text-foreground hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50"
              >
                {t("thread_turn.revert_cancel")}
              </button>
            </Dialog.Close>
            <button
              type="button"
              disabled={busy}
              data-testid="revert-confirm-button"
              onClick={() => { void handleConfirm(); }}
              className="inline-flex items-center gap-1.5 rounded-lg bg-foreground px-3 py-1.5 text-sm font-medium text-background hover:bg-foreground/90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50"
            >
              {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              {t("thread_turn.revert_confirm")}
            </button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/** Right-click on a sent message: Copy message. */
export function useMessageMenu(text: string) {
  const t = useT();
  return useContextActions(text ? () => [
    { id: "copy-message", label: t("ide_threads.copy_message"), icon: Copy, run: () => copyOrThrow(text) },
  ] : null);
}

/** Right-click on a finished answer: Copy answer, Read aloud / Pause / Resume (and Stop), Fork chat. */
export function useAnswerMenu(
  turnId: string,
  answer: string,
  running: boolean,
  onFork?: () => Promise<void> | void,
  sessionId?: string | null,
) {
  const t = useT();
  return useContextActions(!running && (answer || onFork) ? () => {
    const phase = answer ? readAloudPhase(turnId) : null;
    const readAction = phase === "playing"
      ? { id: "read-aloud", label: t("thread_turn.pause_reading"), icon: Pause, run: () => toggleReadAloud(turnId, answer, { sessionId }) }
      : phase === "paused"
        ? { id: "read-aloud", label: t("thread_turn.resume_reading"), icon: Play, run: () => toggleReadAloud(turnId, answer, { sessionId }) }
        : { id: "read-aloud", label: t("thread_turn.read_aloud"), icon: Volume2, run: () => toggleReadAloud(turnId, answer, { sessionId }) };
    const canStop = phase === "playing" || phase === "paused" || phase === "loading";
    return [
      ...(answer ? [
        { id: "copy-answer", label: t("thread_turn.copy_answer"), icon: Copy, run: () => copyOrThrow(answer) },
        readAction,
        ...(canStop ? [{ id: "stop-read-aloud", label: t("thread_turn.stop_reading"), icon: Square, run: async () => { stopReadAloud(); } }] : []),
      ] : []),
      ...(onFork ? [{ id: "fork-chat", label: t("thread_turn.fork_chat"), icon: GitFork, run: onFork }] : []),
    ];
  } : null);
}
