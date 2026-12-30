import { lazy, Suspense, useMemo, useRef, useState, type ReactNode } from "react";
import { Archive, ArrowLeftRight, Check, FileDiff, FileDown, FolderGit2, GitBranch, GitFork, Hash, LayoutList, Loader2, Maximize2, Minimize2, MoreHorizontal, Pencil, Plus, Share2, SquarePlus, X } from "lucide-react";
import { AgentMark } from "@/components/agentic/AgentMark";
import { patchAgentChatSession, type AgentChatSession } from "@/lib/agentChatApi";
import { cn } from "@/lib/utils";
import { fill, loadLocaleChunk, useT } from "@/i18n";
import { useEventStore } from "@/store/events";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useNavSidebarStore } from "@/store/navSidebar";
import { useThemeValue } from "@/hooks/useTheme";
import { DoneGateLabel } from "../PaneDoneGateBadge";
import { GitHubStatusBadge } from "../SessionGitHubBadge";
import { usePaneDoneGate } from "../usePaneDoneGate";
import { THREAD_ENTRY, useThreadGitHub } from "../useSessionGitHub";
import { PaneChangesDialog } from "../PaneChangesDialog";
import { sidePanelTab } from "../sidePanel/sidePanelTabs";
import { ThreadMenuItem, ThreadMenuSeparator, ThreadPopover } from "./ThreadPopover";
import { ThreadOpenInApp } from "./ThreadOpenInApp";
import { copyThreadCode, shownThreadCode } from "./threadCode";
import { forkCodingThread } from "./forkThread";
import { ThreadTitleText } from "./ThreadTitleText";
import { threadTitle, useThreadChatStore } from "./threadModel";

const ContextHandoverDialog = lazy(() => import("./ContextHandoverDialog").then((m) => ({ default: m.ContextHandoverDialog })));
const ShareRunDialog = lazy(() => import("./ShareRunDialog").then((m) => ({ default: m.ShareRunDialog })));

const ACTION = cn(
  "inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors",
  "hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
  "disabled:cursor-default disabled:opacity-40 disabled:hover:bg-transparent",
);

function Action({ label, onClick, disabled, pressed, busy, testId, onPointerEnter, children }: {
  label: string;
  onClick: () => void;
  disabled?: boolean;
  pressed?: boolean;
  /** Its action is under way: said to a screen reader, and no second click starts another. */
  busy?: boolean;
  testId: string;
  onPointerEnter?: () => void;
  children: ReactNode;
}) {
  return <button type="button" aria-label={label} title={label} onClick={onClick} disabled={disabled || busy} aria-pressed={pressed}
    aria-busy={busy || undefined}
    data-testid={testId} onPointerEnter={onPointerEnter} className={cn(ACTION, pressed && "bg-secondary text-foreground")}>
    {children}
  </button>;
}

/**
 * The open thread's title bar: the same controls a grid pane's header has,
 * for a conversation instead of a terminal. Review the changes in the
 * thread's folder, show them in the Git tab, save the conversation as a
 * Markdown file, show or fold the thread's overview card, more actions, make
 * room by folding the sidebar, start another thread, and close this one (it
 * moves to the archive, where the sidebar can bring it back).
 */
export function ThreadHeader({ session, projectId, folder, workspaceId, overview }: {
  session: AgentChatSession;
  projectId: string;
  /** Where the thread's agent works: the project's checkout or the thread's worktree. */
  folder: string;
  /** The IDE's active workspace, which the Git tab shows. */
  workspaceId: string | null;
  /** The thread's overview card, while it can show (no side panel is open): whether it does, and its switch. */
  overview?: { shown: boolean; onToggle: () => void };
}) {
  const t = useT();
  const pushToast = useEventStore((state) => state.pushToast);
  const catalog = useThreadChatStore((state) => state.catalog);
  // The thread list carries the name the coding CLI gave the conversation
  // (or the topic title); the open session alone may still hold the first message.
  const listed = useThreadChatStore((state) => state.sessions.find((row) => row.session_id === session.session_id));
  const appearance = useThemeValue();
  const github = useThreadGitHub(session.session_id);
  const gate = usePaneDoneGate(`thread:${session.session_id}`, THREAD_ENTRY);
  const navCollapsed = useNavSidebarStore((state) => state.collapsed);
  const [menuOpen, setMenuOpen] = useState(false);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [changesOpen, setChangesOpen] = useState(false);
  const [handoverOpen, setHandoverOpen] = useState(false);
  const [shareOpen, setShareOpen] = useState(false);
  const [exporting, setExporting] = useState(false);
  const moreRef = useRef<HTMLButtonElement | null>(null);
  const title = threadTitle(listed ?? session);
  // What the person gives Dodaios to name this agent ("look at #3f9a2c").
  const code = shownThreadCode(listed ?? session);
  const provider = useMemo(() => catalog?.providers.find((row) => row.id === session.provider) ?? null, [catalog, session.provider]);
  const providerLabels = useMemo(
    () => Object.fromEntries((catalog?.providers ?? []).map((row) => [row.id, row.label])),
    [catalog],
  );
  const mark = useMemo(() => (provider?.agent ? { agent: provider.agent, label: provider.label } : null), [provider]);
  // Archiving a thread mid-turn or mid-approval would hide work that needs the person.
  const busy = Boolean((listed ?? session).running) || Boolean((listed ?? session).pending_approvals?.length);

  const rename = async (wanted: string) => {
    const clean = wanted.trim();
    setRenaming(null);
    if (!clean || clean === title) return;
    try {
      await patchAgentChatSession(session.session_id, { title: clean });
      await useThreadChatStore.getState().loadSessions();
    } catch (error) {
      pushToast("error", error instanceof Error ? error.message : String(error));
    }
  };
  const fork = async (worktree: boolean) => {
    try {
      await forkCodingThread({ sessionId: session.session_id, projectId, title, worktree });
    } catch (error) {
      pushToast("error", error instanceof Error ? error.message : String(error));
    }
  };
  // The whole conversation as one Markdown file; the code loads at the click.
  const exportMarkdown = async () => {
    if (exporting) return;
    setExporting(true);
    try {
      const { exportThreadMarkdown } = await import("./exportThread");
      // The agent's messages read under its own name, whether or not it has a mark.
      const saved = await exportThreadMarkdown({ sessionId: session.session_id, title, agentLabel: provider?.label ?? "" });
      // The desktop app says where the file is; a browser shows its own download.
      if (saved.savedPath) {
        pushToast("success", `${t("session_detail.saved_to_downloads")} ${saved.savedPath}`, { filePath: saved.savedPath, filename: saved.filename });
      }
    } catch (error) {
      // The person reads what to do; the cause is for whoever looks into it.
      console.warn("thread export failed", error);
      pushToast("error", fill(t("ide_threads.export.failed"), { thread: title }));
    } finally {
      setExporting(false);
    }
  };
  const reviewChanges = () => useIdeSidePanelStore.getState().openTab("changes");
  const prefetchReview = () => {
    sidePanelTab("changes")?.preload();
  };
  const showInGit = () => useIdeSidePanelStore.getState().openTab("git");
  const newThread = () => useIdeThreadsStore.getState().newThread(projectId);
  const close = () => useIdeThreadsStore.getState().archiveThread(session.session_id);
  const toggleRoom = () => useNavSidebarStore.getState().setCollapsed(!navCollapsed);

  return <>
    <header data-testid="thread-header" aria-label={fill(t("ide_threads.header.label"), { thread: title })}
      className="flex h-9 shrink-0 select-none items-center gap-1 border-b border-border pl-3 pr-1.5">
      {renaming === null
        ? <div className="flex min-w-0 flex-1 items-center gap-2" onDoubleClick={() => setRenaming(title)}>
          {mark && <AgentMark agent={mark.agent} label={mark.label} variant="plain" size="sm" />}
          <ThreadTitleText session={listed ?? session} testId="thread-header-title" className="text-sm font-medium text-foreground" />
          {code && <button type="button" data-testid="thread-header-code" onClick={() => void copyThreadCode(code)}
            onDoubleClick={(event) => event.stopPropagation()}
            title={fill(t("ide_threads.code.hint"), { code })} aria-label={fill(t("ide_threads.code.hint"), { code })}
            className="shrink-0 rounded px-1 py-0.5 font-mono text-[11px] leading-none text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
            {code}
          </button>}
        </div>
        : <form className="flex min-w-0 flex-1 items-center gap-1" onSubmit={(event) => { event.preventDefault(); void rename(renaming); }}>
          <input autoFocus aria-label={fill(t("ide_projects.rename_named"), { target: title })} value={renaming} maxLength={120}
            onChange={(event) => setRenaming(event.target.value)}
            onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); setRenaming(null); } }}
            onBlur={() => void rename(renaming)}
            className="min-w-0 flex-1 rounded-md border border-border bg-background px-2 py-0.5 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring" />
          <button type="submit" aria-label={t("ide_threads.save_name")} className="rounded p-1 text-muted-foreground hover:text-foreground"><Check className="h-4 w-4" /></button>
        </form>}
      <DoneGateLabel gate={gate} appearance={appearance} name={title} />
      <GitHubStatusBadge status={github.status} pending={github.pending} appearance={appearance} />
      <div className="flex shrink-0 items-center gap-0.5">
        <Action label={t("ide_threads.header.review_changes")} onClick={reviewChanges} disabled={!folder}
          testId="thread-header-review-changes" onPointerEnter={prefetchReview}>
          <FileDiff className="h-[15px] w-[15px]" />
        </Action>
        <Action label={t("ide_threads.header.show_in_git")} onClick={showInGit} testId="thread-header-show-in-git">
          <FolderGit2 className="h-[15px] w-[15px]" />
        </Action>
        <Action label={t("ide_threads.share_run.action")} onClick={() => setShareOpen(true)} testId="thread-header-share-run">
          <Share2 aria-hidden className="h-[15px] w-[15px]" />
        </Action>
        <Action label={t("ide_threads.export.markdown")} onClick={() => void exportMarkdown()} busy={exporting} testId="thread-header-export-markdown">
          {exporting ? <Loader2 aria-hidden className="h-[15px] w-[15px] animate-spin motion-reduce:animate-none" /> : <FileDown aria-hidden className="h-[15px] w-[15px]" />}
        </Action>
        {overview && <Action label={t(overview.shown ? "ide_threads.overview.hide" : "ide_threads.overview.show")} onClick={overview.onToggle}
          pressed={overview.shown} testId="thread-header-overview">
          <LayoutList className="h-[15px] w-[15px]" />
        </Action>}
        <button ref={moreRef} type="button" aria-label={fill(t("ide_threads.header.more"), { thread: title })} title={fill(t("ide_threads.header.more"), { thread: title })}
          aria-haspopup="menu" aria-expanded={menuOpen} onClick={() => setMenuOpen(!menuOpen)} data-testid="thread-header-more" className={ACTION}>
          <MoreHorizontal className="h-4 w-4" />
        </button>
        <Action label={t(navCollapsed ? "ide_threads.header.restore" : "ide_threads.header.maximize")} onClick={toggleRoom}
          pressed={navCollapsed} testId="thread-header-maximize">
          {navCollapsed ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
        </Action>
        <Action label={t("ide_threads.new_thread_here")} onClick={newThread} testId="thread-header-new">
          <Plus className="h-4 w-4" />
        </Action>
        <Action label={t("ide_threads.header.close")} onClick={close} disabled={busy} testId="thread-header-close">
          <X className="h-4 w-4" />
        </Action>
      </div>
    </header>
    <ThreadPopover anchor={moreRef} open={menuOpen} onClose={() => setMenuOpen(false)} align="end"
      label={fill(t("ide_threads.header.more"), { thread: title })} width={240}>
      <div role="menu">
        <ThreadMenuItem icon={<Pencil className="h-3.5 w-3.5" />} label={t("ide_threads.rename")}
          onSelect={() => { setMenuOpen(false); setRenaming(title); }} />
        <ThreadMenuItem icon={<SquarePlus className="h-3.5 w-3.5" />} label={t("ide_threads.new_thread_here")}
          onSelect={() => { setMenuOpen(false); newThread(); }} />
        <ThreadMenuItem icon={<ArrowLeftRight className="h-3.5 w-3.5" />} label={t("ide_threads.handover.menu_item")} disabled={busy}
          onSelect={() => { setMenuOpen(false); setHandoverOpen(true); }} />
        <ThreadMenuItem icon={<GitFork className="h-3.5 w-3.5" />} label={t("ide_threads.fork")} disabled={busy}
          onSelect={() => { setMenuOpen(false); void fork(false); }} />
        <ThreadMenuItem icon={<GitBranch className="h-3.5 w-3.5" />} label={t("ide_threads.fork_worktree")} disabled={busy || !folder}
          onSelect={() => { setMenuOpen(false); void fork(true); }} />
        {session && <ThreadOpenInApp session={session} disabled={busy} onDone={() => setMenuOpen(false)} />}
        {code && <ThreadMenuItem icon={<Hash className="h-3.5 w-3.5" />} label={t("ide_threads.code.copy")} hint={<span className="font-mono">{code}</span>}
          onSelect={() => { setMenuOpen(false); void copyThreadCode(code); }} />}
        <ThreadMenuSeparator />
        <ThreadMenuItem icon={<FileDiff className="h-3.5 w-3.5" />} label={t("ide_threads.header.review_changes")} disabled={!folder}
          onSelect={() => { setMenuOpen(false); void loadLocaleChunk("pane_review"); setChangesOpen(true); }} />
        <ThreadMenuItem icon={<FolderGit2 className="h-3.5 w-3.5" />} label={t("ide_threads.header.show_in_git")}
          onSelect={() => { setMenuOpen(false); showInGit(); }} />
        <ThreadMenuItem icon={<Share2 className="h-3.5 w-3.5" />} label={t("ide_threads.share_run.action")}
          onSelect={() => { setMenuOpen(false); setShareOpen(true); }} />
        <ThreadMenuItem icon={<FileDown className="h-3.5 w-3.5" />} label={t("ide_threads.export.markdown")} disabled={exporting}
          onSelect={() => { setMenuOpen(false); void exportMarkdown(); }} />
        <ThreadMenuSeparator />
        <ThreadMenuItem icon={<Archive className="h-3.5 w-3.5" />} label={t("ide_threads.archive")} disabled={busy}
          onSelect={() => { setMenuOpen(false); close(); }} />
      </div>
    </ThreadPopover>
    {folder && <PaneChangesDialog open={changesOpen} onOpenChange={setChangesOpen} workspaceId={workspaceId ?? ""} pane=""
      folder={folder} title={title} />}
    {handoverOpen && <Suspense fallback={null}>
      <ContextHandoverDialog open={handoverOpen} onOpenChange={setHandoverOpen} session={session} projectId={projectId} title={title} folder={folder} />
    </Suspense>}
    {shareOpen && <Suspense fallback={null}>
      <ShareRunDialog
        open={shareOpen}
        onOpenChange={setShareOpen}
        target={{
          kind: "thread",
          session: listed ?? session,
          title,
          folder,
          agentLabel: provider?.label ?? "",
          providerLabels,
        }}
      />
    </Suspense>}
  </>;
}

