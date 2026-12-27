import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Activity, Radar, Bot, ChevronRight, FileDiff, FolderTree, Network, SquareTerminal, X } from "lucide-react";
import { planProgress } from "@/components/agentchat/agentPlan";
import { runningBackgroundTasks, type BackgroundTask } from "@/components/agentchat/backgroundWork";
import type { TimelineItem } from "@/components/agentchat/reduce";
import { plural } from "@/components/agentchat/traceEntries";
import { SiteIcon } from "@/components/agentchat/WebLink";
import { displayAddress, looksLikeAddress, webLinkInfo } from "@/components/agentchat/webLinks";
import { FileTypeIcon } from "@/components/agentic/sidePanel/explorer/FileTypeIcon";
import { BOARD_TONE_TEXT, pullRequestStand } from "@/components/agentic/sidePanel/agentBoard";
import { openLink } from "@/components/agentic/sidePanel/browser/ideBrowserLinks";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { useIdeSidePanelStore, type SidePanelTabId } from "@/store/ideSidePanel";
import { openEditedFile } from "./turnFileDiff";
import { useThreadSubagentsStore } from "@/store/threadSubagents";
import { drawerShown, shellsIn, useThreadTerminalsStore } from "@/store/threadTerminals";
import { GitHubIcon } from "../GitHubIcon";
import { cachedPaneChanges, changeTotals, loadPaneChanges, type PaneChanges, type PaneChangesTarget } from "../paneChangesApi";
import { useThreadGitHub } from "../useSessionGitHub";
import { PlanList } from "./ThreadPlan";
import { PULL_REQUEST_LOOK, pullRequestsOf, type ThreadPullRequest } from "./ThreadPullRequests";
import { LiveClock } from "./ThreadSubagents";
import { usePlanViews } from "./ThreadTimeline";
import { leadsInto, threadLinks, type ThreadLink } from "./threadLinks";
import { currentPlan, editedFiles, folderName, type EditedFile } from "./threadOverviewModel";
import { ThreadCommits, ThreadLoop } from "./ThreadAutomation";
import { ThreadOverviewBranch } from "./ThreadOverviewBranch";
import { ServerRow, useDevServers } from "./ThreadServers";
import { projectPath } from "./threadPaths";

/** How many rows of each list the card shows before the rest fold behind one row. */
export const OVERVIEW_FILES_SHOWN = 4;
export const OVERVIEW_REQUESTS_SHOWN = 3;
export const OVERVIEW_TASKS_SHOWN = 4;
export const OVERVIEW_LINKS_SHOWN = 4;
/** How often the folder's uncommitted work is read again while the agent works. */
const CHANGES_POLL_MS = 15_000;

const NO_AGENTS: readonly { id: string }[] = [];

const ROW = cn(
  "flex min-h-8 w-full min-w-0 items-center gap-2.5 rounded-md px-2 py-1.5 text-left text-sm text-foreground transition-colors",
  "hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
  "disabled:cursor-default disabled:opacity-45 disabled:hover:bg-transparent",
);

/**
 * The uncommitted work in the thread's folder: what the Changes tab lists.
 * Read when the card shows, after every step of the thread, on a beat while
 * the agent works, and when the window comes back to the front.
 */
function useFolderChanges(target: PaneChangesTarget, stamp: number, running: boolean, onScreen: boolean): PaneChanges | null {
  const folder = target.folder ?? "";
  const [reading, setReading] = useState<{ folder: string; changes: PaneChanges } | null>(null);
  useEffect(() => {
    if (!folder || !onScreen) return;
    let stopped = false;
    const read = () => {
      loadPaneChanges(target, "pane")
        .then((changes) => { if (!stopped) setReading({ folder, changes }); })
        // Without an answer the row names its tab and no count; the next read tries again.
        .catch((error: unknown) => console.debug("thread overview: changes unavailable", error));
    };
    read();
    const timer = running ? window.setInterval(read, CHANGES_POLL_MS) : undefined;
    const onShown = () => { if (!document.hidden) read(); };
    document.addEventListener("visibilitychange", onShown);
    window.addEventListener("focus", onShown);
    return () => {
      stopped = true;
      if (timer !== undefined) window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onShown);
      window.removeEventListener("focus", onShown);
    };
  }, [target, folder, stamp, running, onScreen]);
  if (!folder) return null;
  // Another thread's reading is never shown as this one's; the last one of this folder is.
  return reading?.folder === folder ? reading.changes : cachedPaneChanges(target, "pane");
}

/** Lines added and removed, the way a changed file's row counts them. */
function Counts({ added, removed }: { added: number; removed: number }) {
  return <span className="shrink-0 whitespace-nowrap text-xs tabular-nums">
    <span className="text-success">+{added}</span> <span className="text-destructive">-{removed}</span>
  </span>;
}

function Heading({ label, count, children }: { label: string; count?: ReactNode; children?: ReactNode }) {
  return <div className="flex min-w-0 items-baseline gap-1.5 px-2 pb-1 pt-2.5 text-xs font-medium text-muted-foreground">
    <span className="truncate">{label}</span>
    {count !== undefined && <span className="shrink-0 tabular-nums text-muted-foreground/80">{count}</span>}
    {children}
  </div>;
}

/** One of the card's ways into the side panel: its icon, the tab's name, and what the thread knows about it. */
function TabRow({ icon, label, title, testId, onOpen, disabled, children }: {
  icon: ReactNode; label: string; title: string; testId: string; onOpen: () => void; disabled?: boolean; children?: ReactNode;
}) {
  return <button type="button" title={title} onClick={onOpen} disabled={disabled} data-testid={testId} className={ROW}>
    <span className="flex h-4 w-4 shrink-0 items-center justify-center text-muted-foreground">{icon}</span>
    <span className="shrink-0">{label}</span>
    <span className="ml-auto flex min-w-0 items-center gap-2 pl-2 text-xs text-muted-foreground">{children}</span>
  </button>;
}

function RequestRow({ request, stand, onOpen }: {
  request: ThreadPullRequest; stand: { label: string; tone: keyof typeof BOARD_TONE_TEXT }; onOpen: (url: string) => void;
}) {
  const t = useT();
  const look = PULL_REQUEST_LOOK[request.state];
  const sized = request.additions > 0 || request.deletions > 0;
  const where = fill(t("ide_panes.github.open_title"), { destination: fill(t("ide_panes.github.dest_pr"), { number: request.number }) });
  return <button type="button" disabled={!request.url} data-testid={`thread-overview-pr-${request.number}`}
    title={`${request.title || `#${request.number}`}\n${request.repo}\n${where}`}
    onClick={() => { if (request.url) onOpen(request.url); }}
    className={cn(ROW, "items-start")}>
    <span className="flex h-5 w-4 shrink-0 items-center justify-center">
      <GitHubIcon name={look.icon} width={15} height={15} className={cn("shrink-0", look.tone)} />
    </span>
    <span className="flex min-w-0 flex-1 flex-col gap-0.5">
      <span className="flex min-w-0 items-baseline gap-1.5">
        <span className="shrink-0 tabular-nums text-muted-foreground">#{request.number}</span>
        <span className="min-w-0 truncate">{request.title || t(look.label)}</span>
      </span>
      <span className="flex min-w-0 items-center gap-1.5 text-xs">
        <span data-testid={`thread-overview-pr-state-${request.number}`} className={cn("min-w-0 truncate", BOARD_TONE_TEXT[stand.tone])}>
          {t(`ide_side_panel.agents.${stand.label}`)}
        </span>
        {sized && <span className="ml-auto"><Counts added={request.additions} removed={request.deletions} /></span>}
      </span>
    </span>
  </button>;
}

function FileRow({ file, folder, twin, onOpen }: { file: EditedFile; folder: string; twin: boolean; onOpen: () => void }) {
  const t = useT();
  const shown = projectPath(file.path, folder);
  const cut = shown.lastIndexOf("/");
  const name = cut < 0 ? shown : shown.slice(cut + 1);
  const parent = cut < 0 ? "" : shown.slice(0, cut);
  return <button type="button" data-testid="thread-overview-file" title={`${shown}\n${fill(t("thread_turn.open_file_beside"), { file: name })}`}
    onClick={onOpen} className={ROW}>
    <FileTypeIcon path={file.path} />
    <span className="min-w-0 truncate">{name}</span>
    {/* A twin's folder gives way first, cut from its left, so the name stays readable. */}
    {twin && parent && <span dir="rtl" className="min-w-0 shrink-[999] truncate text-left text-xs text-muted-foreground">
      <bdi dir="ltr">{parent}</bdi>
    </span>}
    <span className="ml-auto shrink-0 pl-1"><Counts added={file.added} removed={file.removed} /></span>
  </button>;
}

/**
 * One thing running beside the agent: a shell, an agent it sent to the
 * background, or another task its CLI runs, with how long it has been going.
 * A background agent opens its conversation; a shell has nothing to open.
 */
function TaskRow({ task, onOpen }: { task: BackgroundTask; onOpen?: () => void }) {
  const t = useT();
  const Icon = task.kind === "monitor" ? Radar : task.kind === "shell" ? SquareTerminal : task.kind === "agent" ? Bot : Activity;
  const body = <>
    <span className="flex h-4 w-4 shrink-0 items-center justify-center text-muted-foreground"><Icon aria-hidden className="h-4 w-4" /></span>
    <span className="min-w-0 flex-1 truncate">{task.text}</span>
    {task.sinceMs > 0 && <span className="shrink-0 pl-1 text-xs text-muted-foreground"><LiveClock since={task.sinceMs} /></span>}
  </>;
  if (!onOpen) return <div data-testid="thread-overview-task" data-kind={task.kind} title={task.text} className={cn(ROW, "hover:bg-transparent")}>{body}</div>;
  return <button type="button" data-testid="thread-overview-task" data-kind={task.kind} onClick={onOpen}
    title={`${task.text}\n${t("ide_threads.overview.open_agent")}`} className={ROW}>{body}</button>;
}

/** A web link the agent named: the site's mark, optional title, and the written-out URL. */
function LinkRow({ link, onOpen }: { link: ThreadLink; onOpen: () => void }) {
  const t = useT();
  const info = webLinkInfo(link.url, link.written || link.url);
  if (!info) return null;
  const address = displayAddress(link.url);
  const written = link.written.trim();
  // Keep a distinct human title when the answer wrote one; otherwise show the URL directly.
  const hasTitle = Boolean(
    written &&
    !looksLikeAddress(written) &&
    written.toLowerCase() !== info.site.toLowerCase() &&
    written.toLowerCase() !== info.host.toLowerCase() &&
    written.toLowerCase() !== address.toLowerCase(),
  );
  return <button type="button" data-testid="thread-overview-link" onClick={onOpen}
    title={`${address}\n${fill(t("chat_links.open"), { site: info.site })}`}
    className={cn(ROW, hasTitle && "items-start")}>
    <span className={cn("flex w-4 shrink-0 items-center justify-center", hasTitle ? "h-5" : "h-4")}>
      <SiteIcon host={info.host} className="h-4 w-4" />
    </span>
    {hasTitle
      ? <span className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className="min-w-0 truncate">{written}</span>
          <span className="min-w-0 truncate text-xs text-muted-foreground">{address}</span>
        </span>
      : <span className="min-w-0 flex-1 truncate">{address}</span>}
  </button>;
}

/**
 * A thread's overview: one card beside the conversation, shown while no side
 * panel is open, that says at a glance what the thread's agent touched and
 * leads into the right view with one click.
 *
 * - The side panel's tabs a thread needs most, each with what the thread
 *   knows about it: the uncommitted changes in its folder, the folder itself,
 *   its terminals, the branch it works on.
 * - The web servers running out of its folder; one opens with a click and
 *   can be stopped.
 * - What runs beside the agent right now: background shells, agents and
 *   tasks, each with its clock.
 * - Its pull requests with how each stands (checks, review, merge).
 * - The files its agent edited, newest first; one opens beside the
 *   conversation with what the agent changed in it.
 * - The web links the agent named in its answers, newest first; one opens
 *   in the Browser tab.
 * - The agent's to-do list while it still has open entries.
 *
 * Every number and state is the thread's own: nothing is shown before it is known.
 */
export function ThreadOverview({ sessionId, updatedMs, folder, workspaceId, items, running, onScreen = true, floating, maxHeight, onHide, onNavigate }: {
  sessionId: string;
  /** When the thread last moved; its folder's changes are read again then. */
  updatedMs: number;
  /** Where the thread's agent works: the project's checkout or the thread's worktree. */
  folder: string;
  /** The IDE's active workspace, as the thread's title bar names it for a review. */
  workspaceId: string | null;
  items: readonly TimelineItem[];
  running: boolean;
  /** Pause background folder polling while the thread view is kept warm off screen. */
  onScreen?: boolean;
  /** The column is too narrow for it: it lies over the conversation instead of beside it. */
  floating: boolean;
  maxHeight: number;
  /** Fold the card away. */
  onHide: () => void;
  /** An entry opened what it names; a floating card closes then. */
  onNavigate: () => void;
}) {
  const t = useT();
  const lang = t("trace_report.locale");
  const [branchSwitchTick, setBranchSwitchTick] = useState(0);
  const target = useMemo<PaneChangesTarget>(() => ({ workspaceId: workspaceId ?? "", pane: "", folder }), [workspaceId, folder]);
  const changes = useFolderChanges(target, updatedMs + branchSwitchTick, running, onScreen);
  const { status } = useThreadGitHub(sessionId);
  const shellCount = useThreadTerminalsStore((state) => shellsIn(state.shells, folder).length);
  const requests = useMemo(() => pullRequestsOf(status), [status]);
  const edited = useMemo(() => editedFiles(items), [items]);
  const plan = currentPlan(usePlanViews(items));
  const tasks = useMemo(() => runningBackgroundTasks(items), [items]);
  const { servers, local, refresh: refreshServers } = useDevServers(sessionId, updatedMs, onScreen);
  // A pull request or a running server listed above is not named a second time as a link.
  const links = useMemo(() => threadLinks(items).filter((link) => !requests.some((request) => leadsInto(link.url, request.url))
    && !servers.some((server) => link.url.replace(/\/$/, "") === server.url)), [items, requests, servers]);
  // The sub-agents the thread view published: only one of them has a conversation to open.
  const agents = useThreadSubagentsStore((state) => (state.sessionId === sessionId ? state.rows : NO_AGENTS));
  const [allFiles, setAllFiles] = useState(false);
  const [allRequests, setAllRequests] = useState(false);
  const [allTasks, setAllTasks] = useState(false);
  const [allLinks, setAllLinks] = useState(false);
  const [planOpen, setPlanOpen] = useState(false);

  // Another thread starts with its lists folded again.
  useEffect(() => { setAllFiles(false); setAllRequests(false); setAllTasks(false); setAllLinks(false); setPlanOpen(false); }, [sessionId]);

  const openTab = (id: SidePanelTabId) => { useIdeSidePanelStore.getState().openTab(id); onNavigate(); };
  const openTerminal = () => {
    const terminals = useThreadTerminalsStore.getState();
    // `toggle` would fold a drawer that is already up.
    if (!drawerShown(terminals)) terminals.toggle();
    onNavigate();
  };
  const openAddress = (url: string) => { void openLink(url); onNavigate(); };
  const openAgent = (agentId: string) => { useThreadSubagentsStore.getState().openAgent(sessionId, agentId); onNavigate(); };
  const openFile = (file: EditedFile) => { openEditedFile(file, folder, sessionId); onNavigate(); };
  const inPanel = (tab: string) => fill(t("ide_threads.overview.open_tab"), { tab: t(`ide_side_panel.tabs.${tab}`) });

  const known = changes?.available ? changes.files.filter((file) => !file.is_directory) : null;
  const totals = known ? changeTotals(known) : null;
  // The branch the folder is on; before that is read, the one GitHub names for the thread's work.
  const branch = (changes?.available ? changes.branch : "") || (status?.owned ? status.branch : "");
  const place = folderName(folder);

  const shownRequests = allRequests ? requests : requests.slice(0, OVERVIEW_REQUESTS_SHOWN);
  const shownFiles = allFiles ? edited : edited.slice(0, OVERVIEW_FILES_SHOWN);
  const shownTasks = allTasks ? tasks : tasks.slice(0, OVERVIEW_TASKS_SHOWN);
  const shownLinks = allLinks ? links : links.slice(0, OVERVIEW_LINKS_SHOWN);
  const names = new Map<string, number>();
  for (const file of edited) {
    const name = projectPath(file.path, folder).split("/").pop()?.toLowerCase() ?? "";
    names.set(name, (names.get(name) ?? 0) + 1);
  }
  const progress = plan ? planProgress(plan.items) : null;
  const openPlan = plan && progress && (running || progress.done < progress.total) ? plan : null;
  const current = openPlan?.items.find((item) => item.status === "in_progress") ?? openPlan?.items.find((item) => item.status === "pending");

  return <aside data-testid="thread-overview" data-floating={floating || undefined} aria-label={t("ide_threads.overview.aria")}
    style={{ maxHeight }}
    className={cn(
      "absolute right-3 top-3 flex w-72 flex-col overflow-hidden rounded-xl border border-border text-sm",
      floating ? "bg-popover text-popover-foreground shadow-float" : "bg-card",
    )}>
    <div className="flex shrink-0 items-center gap-1 pl-3 pr-1.5 pt-1.5">
      <span className="min-w-0 flex-1 truncate text-xs font-medium text-muted-foreground">{t("ide_threads.overview.label")}</span>
      <button type="button" onClick={onHide} aria-label={t("ide_threads.overview.hide")} title={t("ide_threads.overview.hide")}
        data-testid="thread-overview-hide"
        className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
        <X aria-hidden className="h-3.5 w-3.5" />
      </button>
    </div>
    <div className="min-h-0 overflow-y-auto overscroll-contain px-1 pb-1 scrollbar-jarvis">
      <TabRow icon={<FileDiff aria-hidden className="h-4 w-4" />} label={t("ide_side_panel.tabs.changes")} title={inPanel("changes")}
        testId="thread-overview-changes" onOpen={() => openTab("changes")} disabled={!folder}>
        {known && <span data-testid="thread-overview-changes-count" className="truncate">
          {fill(t(`ide_threads.files_${plural(lang, known.length)}`), { count: known.length })}
        </span>}
        {totals && known && known.length > 0 && <Counts added={totals.added} removed={totals.removed} />}
      </TabRow>
      <TabRow icon={<FolderTree aria-hidden className="h-4 w-4" />} label={t("ide_side_panel.tabs.files")} title={inPanel("files")}
        testId="thread-overview-files" onOpen={() => openTab("files")} disabled={!folder}>
        {place && <span className="truncate" title={folder}>{place}</span>}
      </TabRow>
      <TabRow icon={<SquareTerminal aria-hidden className="h-4 w-4" />} label={t("ide_threads.terminal")} title={t("ide_threads.show_terminal")}
        testId="thread-overview-terminal" onOpen={openTerminal} disabled={!folder}>
        {shellCount > 0 && <span data-testid="thread-overview-terminal-count" className="tabular-nums">{shellCount}</span>}
      </TabRow>
      {agents.length > 0 && (
        <TabRow icon={<Network aria-hidden className="h-4 w-4" />} label={t("ide_side_panel.tabs.subagents")} title={inPanel("subagents")}
          testId="thread-overview-subagents" onOpen={() => openTab("subagents")}>
          <span data-testid="thread-overview-subagents-count" className="tabular-nums">{agents.length}</span>
        </TabRow>
      )}
      <ThreadOverviewBranch
        folder={folder}
        workspaceId={workspaceId}
        fallbackBranch={branch}
        githubStatus={status}
        stamp={updatedMs}
        running={running}
        onScreen={onScreen}
        onOpenGitTab={() => openTab("git")}
        onBranchSwitched={() => setBranchSwitchTick((n) => n + 1)}
      />

      <ThreadCommits key={JSON.stringify([sessionId, folder])} sessionId={sessionId} folder={folder} revision={updatedMs + branchSwitchTick} visible={onScreen} row={ROW} />
      <ThreadLoop key={"loop:" + sessionId} sessionId={sessionId} visible={onScreen} row={ROW} />

      {servers.length > 0 && <section aria-label={t("ide_threads.overview.servers")} data-testid="thread-overview-servers">
        <Heading label={t("ide_threads.overview.servers")} count={servers.length} />
        {servers.map((server) => <ServerRow key={server.id} server={server} local={local} row={ROW}
          onOpen={() => openAddress(server.url)} onStopped={refreshServers} />)}
      </section>}

      {tasks.length > 0 && <section aria-label={t("ide_threads.overview.background_tasks")} data-testid="thread-overview-tasks">
        <Heading label={t("ide_threads.overview.background_tasks")} count={tasks.length} />
        {shownTasks.map((task) => {
          const agentId = task.agentId && agents.some((agent) => agent.id === task.agentId) ? task.agentId : "";
          return <TaskRow key={task.id} task={task} onOpen={agentId ? () => openAgent(agentId) : undefined} />;
        })}
        {tasks.length > OVERVIEW_TASKS_SHOWN && <More open={allTasks} hidden={tasks.length - OVERVIEW_TASKS_SHOWN}
          onToggle={() => setAllTasks(!allTasks)} testId="thread-overview-tasks-more" />}
      </section>}

      {requests.length > 0 && <section aria-label={t("ide_threads.pull_requests")} data-testid="thread-overview-prs">
        <Heading label={t("ide_threads.pull_requests")} count={`${requests.length}${(status?.more ?? 0) > 0 ? "+" : ""}`} />
        {shownRequests.map((request) => <RequestRow key={`${request.repo}#${request.number}`} request={request}
          stand={pullRequestStand(request, status)} onOpen={openAddress} />)}
        {requests.length > OVERVIEW_REQUESTS_SHOWN && <More open={allRequests} hidden={requests.length - OVERVIEW_REQUESTS_SHOWN}
          onToggle={() => setAllRequests(!allRequests)} testId="thread-overview-prs-more" />}
      </section>}

      {edited.length > 0 && <section aria-label={t("ide_threads.overview.edited_files")} data-testid="thread-overview-edited">
        <Heading label={t("ide_threads.overview.edited_files")} count={edited.length} />
        {shownFiles.map((file) => <FileRow key={file.path} file={file} folder={folder}
          twin={(names.get(projectPath(file.path, folder).split("/").pop()?.toLowerCase() ?? "") ?? 0) > 1}
          onOpen={() => openFile(file)} />)}
        {edited.length > OVERVIEW_FILES_SHOWN && <More open={allFiles} hidden={edited.length - OVERVIEW_FILES_SHOWN}
          onToggle={() => setAllFiles(!allFiles)} testId="thread-overview-edited-more" />}
      </section>}

      {links.length > 0 && <section aria-label={t("ide_threads.overview.links")} data-testid="thread-overview-links">
        <Heading label={t("ide_threads.overview.links")} count={links.length} />
        {shownLinks.map((link) => <LinkRow key={link.url} link={link} onOpen={() => openAddress(link.url)} />)}
        {links.length > OVERVIEW_LINKS_SHOWN && <More open={allLinks} hidden={links.length - OVERVIEW_LINKS_SHOWN}
          onToggle={() => setAllLinks(!allLinks)} testId="thread-overview-links-more" />}
      </section>}

      {openPlan && progress && <section aria-label={t("thread_turn.plan.label")} data-testid="thread-overview-plan">
        <Heading label={t("thread_turn.plan.label")} count={fill(t("thread_turn.plan.progress"), progress)} />
        {planOpen
          ? <div className="px-1 pb-1">
            <PlanList items={openPlan.items} running={running} compact />
            <button type="button" onClick={() => setPlanOpen(false)} data-testid="thread-overview-plan-less"
              className={cn(ROW, "mt-0.5 text-muted-foreground")}>{t("ide_threads.show_less")}</button>
          </div>
          : <button type="button" aria-expanded={false} onClick={() => setPlanOpen(true)} data-testid="thread-overview-plan-open"
            title={t("ide_threads.overview.show_todos")} className={cn(ROW, "flex-col items-stretch gap-1.5")}>
            <span aria-hidden className="h-1 overflow-hidden rounded-full bg-secondary">
              <span className="block h-full rounded-full bg-accent" style={{ width: `${Math.round((progress.done / progress.total) * 100)}%` }} />
            </span>
            {current && <span className="flex min-w-0 items-center gap-1 text-foreground-secondary">
              <span className="min-w-0 flex-1 truncate">{current.status === "in_progress" && current.active ? current.active : current.text}</span>
              <ChevronRight aria-hidden className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
            </span>}
          </button>}
      </section>}
    </div>
  </aside>;
}

/** The row that unfolds a longer list, and folds it again. */
function More({ open, hidden, onToggle, testId }: { open: boolean; hidden: number; onToggle: () => void; testId: string }) {
  const t = useT();
  return <button type="button" aria-expanded={open} onClick={onToggle} data-testid={testId} className={cn(ROW, "text-muted-foreground")}>
    {open ? t("ide_threads.show_less") : fill(t("ide_threads.show_more"), { count: hidden })}
  </button>;
}
