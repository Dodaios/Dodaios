/**
 * Copying a thread message, as a button under it and as right-click entries
 * on it (see lib/contextActions.ts).
 */
import { useEffect, useState } from "react";
import { Check, Copy, GitFork, Loader2, Square, Volume2, VolumeX } from "lucide-react";

import { fill, useT } from "@/i18n";
import { robustCopy } from "@/lib/clipboard";
import { isReadingAloud, stopReadAloud, toggleReadAloud, useReadAloud } from "@/lib/readAloud";
import { cn } from "@/lib/utils";
import { useContextActions } from "@/hooks/useContextActions";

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
 * Reads the answer aloud with the person's own voice; while it reads, the
 * same button stops it. Leaving the conversation stops it too.
 */
export function ReadAloudButton({ id, text }: { id: string; text: string }) {
  const t = useT();
  const { phase, error } = useReadAloud(id);
  const active = phase === "loading" || phase === "playing";
  useEffect(() => () => { if (isReadingAloud(id)) stopReadAloud(); }, [id]);
  const label = phase === "error" ? fill(t("thread_turn.read_aloud_failed"), { error })
    : active ? t("thread_turn.stop_reading") : t("thread_turn.read_aloud");
  return <button type="button" aria-label={label} title={label} aria-pressed={active} data-testid="thread-read-aloud" data-phase={phase ?? "idle"}
    onClick={() => { void toggleReadAloud(id, text); }}
    className={cn("rounded p-1 hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
      phase === "error" ? "text-destructive" : active ? "text-foreground" : "text-muted-foreground")}>
    {phase === "loading" ? <Loader2 className="h-3.5 w-3.5 animate-spin" />
      : phase === "playing" ? <Square className="h-3 w-3 fill-current" />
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

/** Right-click on a sent message: Copy message. */
export function useMessageMenu(text: string) {
  const t = useT();
  return useContextActions(text ? () => [
    { id: "copy-message", label: t("ide_threads.copy_message"), icon: Copy, run: () => copyOrThrow(text) },
  ] : null);
}

/** Right-click on a finished answer: Copy answer, Read aloud, Fork chat. */
export function useAnswerMenu(turnId: string, answer: string, running: boolean, onFork?: () => Promise<void> | void) {
  const t = useT();
  return useContextActions(!running && (answer || onFork) ? () => [
    ...(answer ? [
      { id: "copy-answer", label: t("thread_turn.copy_answer"), icon: Copy, run: () => copyOrThrow(answer) },
      { id: "read-aloud", label: t("thread_turn.read_aloud"), icon: Volume2, run: () => toggleReadAloud(turnId, answer) },
    ] : []),
    ...(onFork ? [{ id: "fork-chat", label: t("thread_turn.fork_chat"), icon: GitFork, run: onFork }] : []),
  ] : null);
}
