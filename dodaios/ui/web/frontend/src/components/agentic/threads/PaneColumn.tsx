import { useEffect, useState, type ReactNode } from "react";
import { AudioLines, LayoutGrid, MessageSquare, X } from "lucide-react";
import { fill, useT } from "@/i18n";
import { useThemeValue } from "@/hooks/useTheme";
import { endThreadVoice, togglePaneVoice } from "@/lib/cliVoiceApi";
import { useEventStore } from "@/store/events";
import { useIdeChatStore } from "@/store/ideChat";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { useIdeThreadsStore, type OpenPane } from "@/store/ideThreads";
import { usePaneTitle } from "@/store/paneRecaps";
import { usePaneReviewsStore } from "@/store/paneReviews";
import { useThreadTerminalsStore } from "@/store/threadTerminals";
import { useWorkspacePanes, useWorkspacePanesStore } from "@/store/workspacePanes";
import { AgentMark } from "../AgentMark";
import { AgenticTerminal } from "../AgenticTerminal";
import { FONT_DEFAULT } from "../paneFont";

function Action({ label, testId, onClick, children }: {
  label: string; testId: string; onClick: () => void; children: ReactNode;
}) {
  return <button type="button" aria-label={label} title={label} data-testid={testId} onClick={onClick}
    className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
    {children}
  </button>;
}

/**
 * A terminal agent in the thread layout's main column, where the thread is.
 *
 * The agent itself, live, under a title bar like a thread's. The grid keeps
 * its own view of the same pane behind the layout, off stage; this one decides
 * the pane's size while it is open (`sizeLead`), so the two never resize the
 * agent in turns. Closing it ends nothing: the thread underneath comes back.
 */
export function PaneColumn({ pane, onScreen, appearance }: {
  pane: OpenPane;
  onScreen: boolean;
  /** The terminals' own light or dark look; absent, the app's theme. */
  appearance?: "light" | "dark";
}) {
  const t = useT();
  const theme = useThemeValue();
  const pushToast = useEventStore((state) => state.pushToast);
  const markReviewed = usePaneReviewsStore((state) => state.markReviewed);
  const panes = useWorkspacePanes();
  const loaded = useWorkspacePanesStore((state) => state.loaded);
  const [restarts, setRestarts] = useState(0);
  // By its lifetime id: a pane that was renamed or moved to another workspace is still this one.
  const row = panes.find((entry) => entry.history_id === pane.historyId) ?? null;
  const workspaceId = row?.workspace_id ?? pane.workspaceId;
  const name = row?.name ?? pane.name;
  const title = usePaneTitle(workspaceId, name) || row?.display_name || name;
  const place = [row?.workspace_name, name].filter(Boolean).join(" · ");

  // The side panel and the terminal drawer show this agent's folder while it
  // is open; the thread underneath names its own again once it is closed.
  const folder = row?.folder ?? "";
  const workspaceName = row?.workspace_name ?? "";
  useEffect(() => {
    if (!folder) return;
    useIdeChatStore.getState().setThreadWorkspace({ id: workspaceId, name: workspaceName, path: folder });
    useThreadTerminalsStore.getState().setFolder(folder);
  }, [workspaceId, workspaceName, folder]);

  // What it finishes while it is on screen has been looked at.
  const settledAt = row?.activity_since;
  useEffect(() => {
    if (onScreen && settledAt !== undefined) markReviewed(pane.historyId);
  }, [onScreen, settledAt, pane.historyId, markReviewed]);

  // A pane that carries on a thread's conversation ends with the look at it:
  // the thread takes no message while the CLI's terminal has it.
  const threadId = row?.thread_id ?? "";
  const failed = (error: unknown) => pushToast("error", error instanceof Error ? error.message : String(error));
  const leave = () => useIdeThreadsStore.getState().closePane();
  const close = () => {
    leave();
    // The list is read again at once: until its next poll the thread would still show voice as on.
    if (threadId) void endThreadVoice(threadId).then(() => useWorkspacePanesStore.getState().load()).catch(failed);
  };
  const showInGrid = () => {
    leave();
    useIdeChatStore.getState().requestPane(workspaceId, name);
  };

  return <section data-testid="thread-pane" data-pane={name} data-workspace={workspaceId}
    aria-label={fill(t("ide_threads.pane.label"), { agent: title })}
    className="flex h-full min-h-0 flex-col bg-background">
    <header className="flex h-9 shrink-0 select-none items-center gap-1 border-b border-border pl-3 pr-1.5">
      <div className="flex min-w-0 flex-1 items-center gap-2">
        {row && <AgentMark agent={row.agent} label={row.display_name} variant="plain" size="sm" />}
        <span data-testid="thread-pane-title" className="truncate text-sm font-medium text-foreground" title={title}>{title}</span>
        <span className="shrink-0 truncate text-xs text-muted-foreground">{place}</span>
      </div>
      {row?.cli_voice && row.status === "live" && <Action label={fill(t("ide_threads.voice.start"), { agent: row.display_name })}
        testId="thread-pane-voice" onClick={() => void togglePaneVoice(name, workspaceId).catch(failed)}>
        <AudioLines className="h-[15px] w-[15px]" />
      </Action>}
      {row && <Action label={t("ide_threads.pane.show_in_grid")} testId="thread-pane-grid" onClick={showInGrid}>
        <LayoutGrid className="h-[15px] w-[15px]" />
      </Action>}
      {threadId && <Action label={t("ide_threads.voice.call.back")} testId="thread-pane-back" onClick={leave}>
        <MessageSquare className="h-[15px] w-[15px]" />
      </Action>}
      <Action label={t(threadId ? "ide_threads.voice.end" : "ide_threads.pane.close")} testId="thread-pane-close" onClick={close}>
        <X className="h-4 w-4" />
      </Action>
    </header>
    <div className="min-h-0 flex-1">
      {row
        ? <AgenticTerminal key={`${row.workspace_id}/${row.history_id}`} headerMode="none" sizeLead
            name={name} workspaceId={workspaceId} agent={row.agent} displayName={row.display_name}
            appearance={appearance ?? theme} fontSize={FONT_DEFAULT} active={onScreen} focused={onScreen}
            onFocus={() => useIdeSidePanelStore.getState().setInUse(false)}
            onAttachError={(message) => pushToast("error", message)}
            restartToken={restarts} onRestart={() => setRestarts((count) => count + 1)} />
        : loaded && <p role="status" className="p-6 text-center text-sm text-muted-foreground">{t("ide_threads.pane.gone")}</p>}
    </div>
  </section>;
}
