import { useEffect, useRef, useState } from "react";
import { Bug, X } from "lucide-react";

import { fill, useT } from "@/i18n";
import type { DebugSelection, DebugSession } from "@/lib/debugApi";
import { cn } from "@/lib/utils";
import { useDebugStore } from "@/store/debugSessions";
import { DebugAttachMenu } from "../sidePanel/debug/DebugAttachMenu";
import {
  attachDebugContext,
  NO_DEBUG_ATTACHMENTS,
  useDebugContextStore,
  type DebugAttachment,
} from "../sidePanel/debug/debugContext";
import { debugAttachmentTitle } from "../sidePanel/debug/debugLabels";
import { ThreadMenuSeparator, ThreadPopover } from "./ThreadPopover";

/**
 * Reads the debug data staged for a thread composer and focuses the composer
 * whenever something is attached to it.
 */
export function useComposerDebugContext(threadKey: string, onFocusRequested: () => void) {
  const items = useDebugContextStore((state) => state.byTarget[threadKey] ?? NO_DEBUG_ATTACHMENTS);
  const focusNonce = useDebugContextStore((state) => state.focusNonce[threadKey] ?? 0);
  const lastFocusRef = useRef(focusNonce);
  const onFocusRef = useRef(onFocusRequested);
  onFocusRef.current = onFocusRequested;

  useEffect(() => {
    lastFocusRef.current = useDebugContextStore.getState().focusNonce[threadKey] ?? 0;
  }, [threadKey]);

  useEffect(() => {
    if (focusNonce === lastFocusRef.current) return;
    lastFocusRef.current = focusNonce;
    onFocusRef.current();
  }, [focusNonce]);

  return items;
}

/**
 * The staged debug data of a thread composer: one pill per attached session,
 * scope, variable or expression. Works the same for every coding-agent runner,
 * because the data travels as text inside the message.
 */
export function ComposerDebugStrip({ threadKey, items, className }: {
  threadKey: string;
  items: readonly DebugAttachment[];
  className?: string;
}) {
  const t = useT();
  const [shown, setShown] = useState<string | null>(null);
  if (items.length === 0) return null;
  const store = useDebugContextStore.getState();
  const preview = items.find((item) => item.id === shown);
  return (
    <div role="region" aria-label={t("ide_side_panel.debug.strip_label")} data-testid="composer-debug-context"
      className={cn("flex flex-col gap-1.5", className)}>
      <div className="flex flex-wrap items-center gap-1.5">
        {items.map((item) => {
          const title = debugAttachmentTitle(item.label, t);
          return (
            <span key={item.id} data-testid="composer-debug-item"
              className="inline-flex max-w-full items-center gap-1 rounded-lg border border-border/75 bg-secondary/45 py-1 pl-1 pr-1 text-xs text-foreground">
              {/* A click shows the exact text the agent will receive. */}
              <button type="button" aria-expanded={item.id === shown} title={t("ide_side_panel.debug.strip_show")}
                data-testid="composer-debug-show" onClick={() => setShown(item.id === shown ? null : item.id)}
                className="inline-flex min-w-0 items-center gap-1.5 rounded-md px-1 text-left transition-colors hover:text-foreground-strong focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                <Bug aria-hidden className="h-3.5 w-3.5 shrink-0 text-amber-500" />
                <span className="min-w-0 truncate">{title}</span>
              </button>
              <button type="button" aria-label={fill(t("ide_side_panel.debug.strip_remove"), { item: title })}
                data-testid="composer-debug-remove" onClick={() => store.remove(threadKey, item.id)}
                className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                <X className="h-3 w-3" aria-hidden />
              </button>
            </span>
          );
        })}
      </div>
      {preview && (
        <pre data-testid="composer-debug-preview" tabIndex={0}
          className="max-h-48 overflow-auto rounded-lg border border-border/60 bg-background/60 p-2 font-mono text-[11px] leading-[1.45] text-foreground scrollbar-jarvis">
          {preview.text}
        </pre>
      )}
    </div>
  );
}

const isPaused = (session: DebugSession) => session.status === "paused" && session.pause !== null;

/**
 * The composer's "attach a debug session" button. It appears only while a
 * program is paused in the debugger, and offers what of it to give the agent.
 */
export function ComposerDebugAttach({ threadKey }: { threadKey: string }) {
  const t = useT();
  const sessions = useDebugStore((state) => state.sessions);
  const paused = sessions.filter(isPaused);
  const anchor = useRef<HTMLButtonElement | null>(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  if (paused.length === 0) return null;

  const pick = async (session: DebugSession, selection: DebugSelection) => {
    setBusy(true);
    setProblem("");
    try {
      await attachDebugContext(threadKey, session, selection);
      setOpen(false);
    } catch (error) {
      setProblem(error instanceof Error ? error.message : String(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <button ref={anchor} type="button" aria-haspopup="menu" aria-expanded={open}
        aria-label={t("ide_side_panel.debug.composer_attach")} title={t("ide_side_panel.debug.composer_attach")}
        data-testid="composer-debug-attach" onClick={() => { setProblem(""); setOpen((value) => !value); }}
        className="relative flex h-8 w-8 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
        <Bug className="h-4 w-4" aria-hidden />
        <span aria-hidden className="absolute right-1.5 top-1.5 h-1.5 w-1.5 rounded-full bg-amber-500" />
      </button>
      <ThreadPopover anchor={anchor} open={open} onClose={() => setOpen(false)} align="end" side="top" width={340}
        label={t("ide_side_panel.debug.attach_menu")}>
        {paused.map((session, index) => (
          <div key={session.id}>
            {index > 0 && <ThreadMenuSeparator />}
            <DebugAttachMenu session={session} disabled={busy} onPick={(selection) => void pick(session, selection)} />
          </div>
        ))}
        {problem && <p role="alert" className="px-2 py-1.5 text-xs text-destructive">{problem}</p>}
      </ThreadPopover>
    </>
  );
}
