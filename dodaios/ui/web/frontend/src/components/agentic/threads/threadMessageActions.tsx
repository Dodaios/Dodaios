/**
 * Copying a thread message, as a button under it and as right-click entries
 * on it (see lib/contextActions.ts).
 */
import { useEffect, useRef, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { Check, Copy, FileDiff, GitBranch, GitFork, Loader2, Pause, Play, RotateCcw, Square, Volume2, VolumeX, X } from "lucide-react";

import { fill, useT } from "@/i18n";
import { ThreadPopover } from "./ThreadPopover";
import {
  fetchSessionCheckpoints,
  fetchTurnCheckpointDiff,
  nameFiles,
  revertSessionCheckpoint,
  type RevertCheckpointResult,
  type TurnCheckpointDiff,
} from "@/lib/checkpointApi";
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
  const reason = error === "empty" ? t("thread_turn.read_aloud_empty")
    : error === "limit" ? t("thread_turn.read_aloud_limit")
      : error === "access" ? t("thread_turn.read_aloud_access")
        : error === "playback" ? t("thread_turn.read_aloud_playback")
          : t("thread_turn.read_aloud_voice");
  const label = phase === "error" ? fill(t("thread_turn.read_aloud_failed"), { error: reason })
    : phase === "loading" ? t("thread_turn.stop_reading")
      : phase === "playing" ? t("thread_turn.pause_reading")
        : phase === "paused" ? t("thread_turn.resume_reading")
          : t("thread_turn.read_aloud");
  return <>
    <button type="button" aria-label={label} title={label} aria-pressed={active} data-testid="thread-read-aloud" data-phase={phase ?? "idle"}
      onClick={() => { void toggleReadAloud(id, text, { sessionId }); }}
      className={cn("rounded p-1 hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        phase === "error" ? "text-destructive" : active ? "text-foreground" : "text-muted-foreground")}>
      {phase === "loading" ? <Loader2 className="h-3.5 w-3.5 animate-spin" />
        : phase === "playing" ? <Pause className="h-3.5 w-3.5" />
          : phase === "paused" ? <Play className="h-3.5 w-3.5 fill-current" />
            : phase === "error" ? <VolumeX className="h-3.5 w-3.5" />
              : <Volume2 className="h-3.5 w-3.5" />}
    </button>
    {phase === "error" && <span role="alert" className="order-last min-w-0 text-destructive">{label}</span>}
  </>;
}

export interface ForkTurnOptions {
  worktree?: boolean;
}

/**
 * Forks the conversation at this finished turn into a new coding thread in
 * the sidebar. When the thread has a local git-capable folder, clicking opens
 * a compact menu letting the person choose between a fresh git worktree
 * (restoring this turn's saved git checkpoint when available) and forking in
 * the same folder.
 */
export function ForkButton({
  onFork,
  disabled,
  canForkWorktree = false,
  hasCheckpoint = false,
  isEarlierTurn = false,
}: {
  onFork: (options?: ForkTurnOptions) => Promise<void> | void;
  disabled?: boolean;
  canForkWorktree?: boolean;
  hasCheckpoint?: boolean;
  isEarlierTurn?: boolean;
}) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const label = busy ? t("thread_turn.forking_chat") : t("thread_turn.fork_chat");
  const run = async (options?: ForkTurnOptions) => {
    if (busy || disabled) return;
    setOpen(false);
    setBusy(true);
    try {
      await (options ? onFork(options) : onFork());
    } finally {
      setBusy(false);
    }
  };
  const worktreeOption = (
    <button
      key="worktree"
      type="button"
      role="menuitem"
      data-testid="thread-fork-worktree"
      onClick={() => { void run({ worktree: true }); }}
      className="flex w-full items-start gap-2.5 rounded-md px-2 py-1.5 text-left transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
    >
      <GitBranch className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
      <span className="min-w-0 flex-1">
        <span className="block text-sm font-medium text-foreground">{t("ide_threads.fork_worktree")}</span>
        <span className="block text-xs text-muted-foreground">
          {hasCheckpoint ? t("thread_turn.fork_worktree_checkpoint_hint") : t("thread_turn.fork_worktree_head_hint")}
        </span>
      </span>
    </button>
  );
  const sameFolderOption = (
    <button
      key="here"
      type="button"
      role="menuitem"
      data-testid="thread-fork-here"
      onClick={() => { void run({ worktree: false }); }}
      className="flex w-full items-start gap-2.5 rounded-md px-2 py-1.5 text-left transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
    >
      <GitFork className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
      <span className="min-w-0 flex-1">
        <span className="block text-sm font-medium text-foreground">{t("thread_turn.fork_here")}</span>
        <span className="block text-xs text-muted-foreground">{t("thread_turn.fork_here_hint")}</span>
      </span>
    </button>
  );
  return (
    <>
      <button
        ref={buttonRef}
        type="button"
        aria-label={label}
        title={label}
        aria-busy={busy || undefined}
        aria-haspopup={canForkWorktree ? "menu" : undefined}
        aria-expanded={canForkWorktree ? open : undefined}
        disabled={disabled || busy}
        data-testid="thread-fork-turn"
        onClick={() => {
          if (canForkWorktree) {
            setOpen((prev) => !prev);
          } else {
            void run();
          }
        }}
        className="rounded p-1 text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default disabled:opacity-40 disabled:hover:bg-transparent"
      >
        {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <GitFork className="h-3.5 w-3.5" />}
      </button>
      {canForkWorktree && (
        <ThreadPopover
          anchor={buttonRef}
          open={open}
          onClose={() => setOpen(false)}
          align="start"
          width={284}
          label={label}
        >
          <div role="menu" className="space-y-0.5">
            {isEarlierTurn ? [worktreeOption, sameFolderOption] : [sameFolderOption, worktreeOption]}
          </div>
        </ThreadPopover>
      )}
    </>
  );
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
      if (result.not_restored?.length) {
        useEventStore.getState().pushToast("warning", fill(t("ide_threads.not_restored"), { files: nameFiles(result.not_restored) }));
      }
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
        <Dialog.Overlay className="fixed inset-0 z-50 bg-scrim/50 backdrop-blur-[1px]" />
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

function diffLineClass(line: string): string {
  if (line.startsWith("diff --git ") || line.startsWith("index ") || line.startsWith("--- ") || line.startsWith("+++ ")) {
    return "bg-secondary/40 font-semibold text-muted-foreground";
  }
  if (line.startsWith("@@")) {
    return "bg-secondary/60 text-muted-foreground";
  }
  if (line.startsWith("+")) {
    return "diff-line-add bg-success/10 text-success";
  }
  if (line.startsWith("-")) {
    return "diff-line-del bg-destructive/10 text-destructive";
  }
  return "text-foreground/85";
}

/**
 * Opens a modal showing the turn-scoped git diff for a saved per-turn
 * checkpoint (only the changes introduced by this turn vs the previous turn).
 */
export function TurnDiffButton({
  turnId,
  sessionId,
  disabled,
}: {
  turnId: string;
  sessionId: string;
  disabled?: boolean;
}) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [diff, setDiff] = useState<TurnCheckpointDiff | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    setDiff(null);
    setCopied(false);
    void fetchTurnCheckpointDiff(sessionId, turnId)
      .then((data) => {
        if (!cancelled) setDiff(data);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, sessionId, turnId]);

  const label = t("thread_turn.view_turn_diff");
  const patchLines = diff?.patch ? diff.patch.split("\n") : [];

  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Trigger asChild>
        <button
          type="button"
          aria-label={label}
          title={label}
          disabled={disabled}
          data-testid="thread-turn-diff-btn"
          className="rounded p-1 text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default disabled:opacity-40 disabled:hover:bg-transparent"
        >
          <FileDiff className="h-3.5 w-3.5" />
        </button>
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-scrim/50 backdrop-blur-[1px]" />
        <Dialog.Content
          data-testid="thread-turn-diff-dialog"
          className="fixed left-1/2 top-1/2 z-50 flex max-h-[82vh] w-[min(860px,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 flex-col rounded-xl border border-border bg-popover p-5 text-popover-foreground shadow-float focus:outline-none"
        >
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <Dialog.Title className="text-base font-semibold text-foreground-strong">
                {t("thread_turn.turn_diff_title")}
              </Dialog.Title>
              <Dialog.Description className="mt-0.5 text-xs text-muted-foreground">
                {t("thread_turn.time_legacy")}
              </Dialog.Description>
            </div>
            <div className="flex shrink-0 items-center gap-1.5">
              {diff && diff.patch && (
                <button
                  type="button"
                  data-testid="thread-turn-diff-copy"
                  onClick={() => {
                    void robustCopy(diff.patch).then(() => {
                      setCopied(true);
                      window.setTimeout(() => setCopied(false), 1200);
                    });
                  }}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-1 text-xs font-medium text-foreground hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                  {copied ? t("thread_turn.turn_diff_copied") : t("thread_turn.turn_diff_copy_patch")}
                </button>
              )}
              <Dialog.Close asChild>
                <button
                  type="button"
                  aria-label={t("thread_turn.turn_diff_close")}
                  className="rounded p-1 text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <X className="h-4 w-4" />
                </button>
              </Dialog.Close>
            </div>
          </div>

          <div className="mt-3 flex min-h-0 flex-1 flex-col gap-3 overflow-hidden">
            {loading && (
              <div className="flex items-center gap-2 py-8 text-sm text-muted-foreground">
                <Loader2 className="h-4 w-4 animate-spin" />
                <span>{t("thread_turn.turn_diff_loading")}</span>
              </div>
            )}

            {!loading && error && (
              <p role="alert" className="rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">
                {error}
              </p>
            )}

            {!loading && !error && !!diff?.left_out?.length && (
              <p role="note" className="break-words text-sm text-muted-foreground">{fill(t("ide_threads.not_shown"), { files: nameFiles(diff.left_out) })}</p>
            )}

            {!loading && !error && diff && diff.files.length === 0 && !diff.patch.trim() && (
              <p className="py-6 text-sm text-muted-foreground">{t("thread_turn.turn_diff_empty")}</p>
            )}

            {!loading && !error && diff && diff.files.length > 0 && (
              <ul
                data-testid="thread-turn-diff-files"
                className="max-h-32 shrink-0 space-y-1 overflow-y-auto rounded-lg border border-border/70 bg-secondary/35 px-3 py-2 font-mono text-xs scrollbar-jarvis"
              >
                {diff.files.map((file) => (
                  <li key={file.path} className="flex items-center justify-between gap-3">
                    <span className="min-w-0 truncate text-foreground">{file.path}</span>
                    <span className="inline-flex shrink-0 items-baseline gap-1.5 tabular-nums">
                      {file.added > 0 && <span className="text-success">+{file.added}</span>}
                      {file.removed > 0 && <span className="text-destructive">-{file.removed}</span>}
                    </span>
                  </li>
                ))}
              </ul>
            )}

            {!loading && !error && diff && diff.truncated && (
              <p className="text-xs text-muted-foreground">{t("thread_turn.turn_diff_truncated")}</p>
            )}

            {!loading && !error && diff && patchLines.length > 0 && (
              <pre
                data-testid="thread-turn-diff-patch"
                className="m-0 min-h-0 flex-1 overflow-auto rounded-lg border border-border bg-card py-2 font-mono text-xs leading-5 scrollbar-jarvis"
              >
                {patchLines.map((line, index) => (
                  <div key={index} className={cn("whitespace-pre px-3", diffLineClass(line))}>
                    {line || " "}
                  </div>
                ))}
              </pre>
            )}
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
  onForkWorktree?: () => Promise<void> | void,
) {
  const t = useT();
  return useContextActions(!running && (answer || onFork || onForkWorktree) ? () => {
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
      ...(onForkWorktree ? [{ id: "fork-worktree", label: t("ide_threads.fork_worktree"), icon: GitBranch, run: onForkWorktree }] : []),
    ];
  } : null);
}
