import { ImageEditContext } from "@/components/agentchat/MediaPreview";
import { useQuestionPreview } from "./useQuestionPreview";
import { visibleChatItems } from "@/store/chatHistory";
import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, Check, ChevronDown, FolderPlus, Loader2, X } from "lucide-react";
import { fetchLinkedRepos, prepareGit } from "@/lib/gitApi";
import { useTeamThreads } from "@/lib/teamThreadsApi";
import type { AgentChatSession } from "@/lib/agentChatApi";
import type { TimelineItem } from "@/components/agentchat/reduce";
import { withOutbox } from "@/components/agentchat/outbox";
import { useEventStore } from "@/store/events";
import { fill, translate, useT } from "@/i18n";
import { useIdeChatStore } from "@/store/ideChat";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { useThreadOverviewStore } from "@/store/threadOverview";
import { threadPanelWorkspace } from "@/store/panelWorkspace";
import { isCloudTarget } from "@/lib/agentCloudApi";
import { useIdeThreadsStore, type SplitThread, type ThreadSelection } from "@/store/ideThreads";
import { useThreadGroupsStore } from "@/store/threadGroups";
import { ThreadGroupIcon } from "./threadGroupIcons";
import { openSubagentOf, useThreadSubagentsStore, type SubagentRow } from "@/store/threadSubagents";
import { ThreadBranchBar, type ThreadCheckout } from "./ThreadBranchBar";
import { ThreadHandoff } from "./ThreadHandoff";
import { ThreadCloudBar } from "./ThreadCloudBar";
import { ThreadCallBar, useThreadCall } from "./ThreadCallBar";
import { ThreadComposer } from "./ThreadComposer";
import { useAlsoModels } from "./AlsoModels";
import { ThreadHandoverChip } from "./ThreadHandoverChip";
import { ThreadVoiceButton } from "./ThreadVoiceButton";
import { ThreadHeader } from "./ThreadHeader";
import { ThreadMenuItem, ThreadPopover } from "./ThreadPopover";
import { ThreadOverview } from "./ThreadOverview";
import { overviewFit } from "./threadOverviewModel";
import { cn } from "@/lib/utils";
import { MagicWords, SlashCommands, ThreadTimeline } from "./ThreadTimeline";
import { ThreadImageFolder } from "./threadPictures";
import { MAGIC_WORD_RUNNERS } from "@/lib/magicWords";
import { CurrentSubagents, OpenSubagent, SubagentDock, SubagentHeader } from "./ThreadSubagents";
import { useRecalledMessages, withoutRecalled } from "./recalledMessages";
import { listSubagents, mergeDiscovered, subagentPath, subagentTimeline, withTranscript } from "./subagents";
import { PrepareSubagent, useSubagentDiscovery, useSubagentTranscript } from "./useSubagentDiscovery";
import { compactTitle, isThreadTitlePending, projectIdFor, startingSeat, threadTitle, useThreadChat, useThreadChatStore } from "./threadModel";
import { forkCodingThread } from "./forkThread";
import { openSideChatWithQuote, useComposerQuotesStore } from "./threadQuotes";
import { IdeEmptyState } from "../IdeEmptyState";

// Team threads carry their own canvas, planner, and roster choreography; load
// them only when a team thread is selected.
const TeamThreadView = lazy(() =>
  import("./team/TeamThreadView").then((module) => ({ default: module.TeamThreadView })),
);

const NO_ITEMS: TimelineItem[] = [];
/** The thread's title bar and a team member's "back to the team" line (`h-9`). */
const BAR_PX = 36;
/** The overview card's distance from the title bar above and the viewport's bottom edge. */
const OVERVIEW_GAP_PX = 12;
/** The card never gets shorter than this; a very low window scrolls it instead. */
const OVERVIEW_MIN_HEIGHT_PX = 160;
/** Fallback when an older catalog omits `subagent_discovery` on provider rows. */
const DISCOVERY_FALLBACK_RUNNERS = new Set(["codex-cli", "agy-cli", "opencode-cli", "grok-cli"]);
/**
 * The IDE's thread layout: one conversation with a coding agent at a time.
 *
 * A thread is the agent's own CLI session driven through its binary, so its
 * tools, skills, MCP servers, permissions and login are the CLI's. The view
 * opens the thread picked in the sidebar, or a draft in a project whose first
 * message starts the thread — in the project's checkout or a fresh worktree.
 */
export function ThreadView({ onScreen, column }: {
  onScreen: boolean;
  /** A side column's thread; absent for the main column, which shows what the sidebar picked. */
  column?: SplitThread | { projectId: string; sessionId: string | null; folder: string };
}) {
  const t = useT();
  const panelFolder = column && "folder" in column ? column.folder : null;
  // The main column's store, or the side column's own (from its provider).
  const chatStore = useThreadChat();
  const pushToast = useEventStore((state) => state.pushToast);
  const projects = useIdeProjectsStore((state) => state.projects);
  const projectsLoaded = useIdeProjectsStore((state) => state.loaded);
  const activeWorkspaceId = useIdeProjectsStore((state) => state.activeWorkspaceId);
  const connectProject = useIdeProjectsStore((state) => state.connectProject);
  const openPlayground = useIdeProjectsStore((state) => state.openPlayground);
  const playgroundBusy = useIdeProjectsStore((state) => state.playgroundBusy);
  const picked = useIdeThreadsStore((state) => state.selection);
  const selection = useMemo<ThreadSelection>(
    () => (column ? { projectId: column.projectId, sessionId: column.sessionId } : picked),
    [column?.projectId, column?.sessionId, picked],
  );
  // A terminal agent or the grid owns the workspace while it is in front.
  const covered = useIdeThreadsStore((state) => state.layout !== "threads" || state.pane !== null);
  const projectOf = useIdeThreadsStore((state) => state.projectOf);
  const sidebarFocus = useIdeThreadsStore((state) => state.focusNonce);
  // A side column never takes the focus a sidebar click asks for.
  const focusNonce = column ? 0 : sidebarFocus;
  // The thread list is the sidebar's, kept fresh there; a side column's own store holds one thread.
  const sessions = useThreadChatStore((state) => state.sessions);
  const activeSessionId = chatStore((state) => state.activeSessionId);
  const activeSession = chatStore((state) => state.activeSession);
  const timeline = chatStore((state) => state.timeline);
  const outbox = chatStore((state) => state.outbox);
  const recalled = useRecalledMessages((state) => (activeSessionId ? state.bySession[activeSessionId] : undefined));
  const draft = chatStore((state) => state.draft);
  const catalog = chatStore((state) => state.catalog);
  const lastError = chatStore((state) => state.lastError);
  const [checkout, setCheckout] = useState<ThreadCheckout>("current");
  const [base, setBase] = useState("");
  const [inRepo, setInRepo] = useState(false);
  const [projectMenu, setProjectMenu] = useState(false);
  const [composerHeight, setComposerHeight] = useState(160);
  // The overview card shows while no side panel is open, and gives way to one.
  const sidePanelOpen = useIdeSidePanelStore((state) => state.open);
  const overviewHidden = useThreadOverviewStore((state) => state.hidden);
  // A column too narrow to hold the card beside the conversation opens it over it, until it is used or left.
  const [overviewPeek, setOverviewPeek] = useState(false);
  const [viewBox, setViewBox] = useState({ width: 0, height: 0 });
  // The sub-agent whose conversation shows instead of the main thread's, by its spawn
  // call. It lives in a store so the sidebar's sub-agent rows open it too.
  const openAgent = useThreadSubagentsStore((state) => openSubagentOf(state.open, selection.sessionId));
  // This column's thread: a side column opens its own sub-agents, not the sidebar's pick.
  const ownSessionId = selection.sessionId;
  const setOpenAgent = useCallback((id: string | null) => {
    if (ownSessionId) useThreadSubagentsStore.getState().openAgent(ownSessionId, id);
  }, [ownSessionId]);
  const projectAnchor = useRef<HTMLButtonElement | null>(null);
  // The draft whose first message is on its way: its session belongs to this project.
  const startingIn = useRef<string | null>(null);

  const visible = useMemo(() => projects.filter((project) => !project.archived && !project.scratch), [projects]);
  const listedSession = selection.sessionId
    ? sessions.find((row) => row.session_id === selection.sessionId) ?? null
    : null;
  const session = selection.sessionId
    ? (activeSession?.session_id === selection.sessionId ? activeSession : listedSession)
    : null;
  // Claude Code acts on "ultrathink" / "ultracode": its sent messages show them in the rainbow.
  const sessionRow = catalog?.providers.find((row) => row.id === session?.provider);
  const sessionRunner = sessionRow?.runner ?? "";
  const magicWords = MAGIC_WORD_RUNNERS.has(sessionRunner);
  // An agent that reads slash commands: a sent "/goal" shows in the command blue.
  const slashCommands = Boolean(sessionRow?.typeahead?.includes("/"));
  const fallbackProject = visible.find((project) => project.workspaces.some((workspace) => workspace.id === activeWorkspaceId)) ?? visible[0] ?? null;
  const selectedProject = visible.find((entry) => entry.id === selection.projectId)
    ?? (session ? visible.find((entry) => entry.id === projectIdFor(session, visible, projectOf)) : undefined)
    ?? fallbackProject;
  const project = useMemo(() => selectedProject && panelFolder
    ? { ...selectedProject, path: panelFolder } : selectedProject, [selectedProject, panelFolder]);
  const folder = session?.cwd || project?.path || "";
  // A team thread on screen is neither a thread nor a thread's draft.
  const isDraft = selection.sessionId === null && !selection.team;
  const originatingProject = project?.id;
  const also = useAlsoModels({ enabled: isDraft && inRepo && !draft.computerId, project, base });
  const ownWorktree = also.count > 0 || checkout === "worktree";
  const draftGroup = isDraft ? selection.groupId : undefined;
  // The click on the voice button shows at once; the agent's terminal needs a moment to be there.
  const [dialing, setDialing] = useState<{ agent: string; from: string | null; thread?: string } | null>(null);
  const rememberCreated = useCallback((created: AgentChatSession) => {
    setDialing((agent) => agent && { ...agent, thread: created.session_id });
    if (originatingProject) useIdeThreadsStore.getState().rememberProject(created.session_id, originatingProject);
    if (draftGroup) void useThreadGroupsStore.getState().assign(created.session_id, draftGroup);
  }, [originatingProject, draftGroup]);

  // The side panel, editor and terminal drawer show this thread's
  // folder, not whatever workspace the grid has in front.
  const openWorkspaces = useIdeChatStore((state) => state.workspaces);
  const projectName = project?.name ?? "";
  // Even behind an open editor, a sidebar pick must move all three panels together.
  useLayoutEffect(() => {
    if (column || covered) return;
    useIdeChatStore.getState().setThreadWorkspace(threadPanelWorkspace(folder, projectName, openWorkspaces));
  }, [column, covered, folder, projectName, openWorkspaces]);
  useEffect(() => (column ? undefined : () => useIdeChatStore.getState().setThreadWorkspace(null)), [column]);

  // Keep the store on what the sidebar picked. A layout effect runs before
  // paint so a cached or preloaded thread swaps in one frame without flashing
  // an empty timeline first. A draft's first message creates its session: that
  // is this project's thread now — unless the person moved on while it was
  // being created; then it only remembers where it belongs, and the thread they
  // picked is what shows.
  useLayoutEffect(() => {
    if (panelFolder) {
      if (activeSessionId) startingIn.current = null;
      return;
    }
    const store = chatStore.getState();
    const threads = useIdeThreadsStore.getState();
    const pending = startingIn.current;
    const created = pending && store.activeSessionId && store.activeSessionId !== selection.sessionId ? store.activeSessionId : null;
    if (pending && created) {
      startingIn.current = null;
      if (!selection.sessionId && !selection.team && selection.projectId === pending) {
        threads.adoptThread(created, pending);
        return;
      }
      threads.rememberProject(created, pending);
    } else if (pending && (selection.sessionId || selection.team)) {
      // The person opened another thread before the draft's thread existed:
      // the send files that thread under its project itself (onSessionCreated),
      // and a leftover mark must not refile or adopt a later thread.
      startingIn.current = null;
    }
    if (selection.sessionId) {
      if (store.activeSessionId !== selection.sessionId) store.openSession(selection.sessionId);
      return;
    }
    if (startingIn.current) return; // the draft's first message is on its way
    if (selection.team) return; // a team thread shows; the thread store keeps what it has
    if (store.activeSessionId || store.timeline.items.length > 0) store.newChat();
  }, [selection.sessionId, selection.projectId, selection.team, activeSessionId, panelFolder]);

  // The agents are listed the moment the view opens, not when a menu is.
  useEffect(() => {
    const store = chatStore.getState();
    if (!store.catalog || store.catalogStale) void store.loadCatalog();
  }, []);

  // A new draft starts in its project's own checkout, on the agent and model
  // the person picked last — never on whatever thread happened to be open.
  useEffect(() => {
    if (!isDraft) return;
    setCheckout("current");
    setBase("");
    const draftNow = chatStore.getState().draft;
    const seat = startingSeat(chatStore.getState());
    if (seat.provider !== draftNow.provider || seat.model !== draftNow.model
      || seat.effort !== draftNow.effort || seat.permissionMode !== draftNow.permissionMode) {
      void chatStore.getState().setDraft(seat);
    }
  }, [isDraft, selection.projectId, sessions.length > 0, Boolean(catalog)]);

  // A draft runs in its project's folder.
  useEffect(() => {
    if (!isDraft || !project || activeSessionId || startingIn.current) return;
    if (chatStore.getState().draft.cwd !== project.path) void chatStore.getState().setDraft({ cwd: project.path });
  }, [isDraft, project, activeSessionId, draft.cwd]);

  // Keep the open thread marked as read.
  useEffect(() => {
    const row = sessions.find((entry) => entry.session_id === selection.sessionId);
    if (row && onScreen) useIdeThreadsStore.getState().markSeen(row.session_id, row.updated_ms);
  }, [sessions, selection.sessionId, onScreen]);

  // How tall the composer is, so the conversation scrolls clear of it. The
  // box only exists once the thread has messages — a draft's first send
  // mounts it later — so it is measured whenever it attaches, not on mount.
  const composerObserver = useRef<ResizeObserver | null>(null);
  const composerBox = useCallback((box: HTMLDivElement | null) => {
    composerObserver.current?.disconnect();
    composerObserver.current = null;
    if (!box) return;
    // Ignore 0px measurements while hidden behind the grid so returning keeps
    // the exact bottom inset without a layout jump.
    const measure = () => {
      const height = box.offsetHeight;
      if (height > 0) setComposerHeight((prev) => (prev === height ? prev : height));
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(box);
    composerObserver.current = observer;
  }, []);

  // How wide and tall the thread's column is: whether the overview card fits beside the conversation.
  const viewObserver = useRef<ResizeObserver | null>(null);
  const viewRoot = useCallback((node: HTMLDivElement | null) => {
    viewObserver.current?.disconnect();
    viewObserver.current = null;
    if (!node) return;
    // Ignore 0x0 measurements while display:none behind the grid so the
    // overview card and right inset never collapse and pop back in on return.
    const measure = () => {
      const width = node.clientWidth;
      const height = node.clientHeight;
      if (width === 0 && height === 0) return;
      setViewBox((prev) => (
        prev.width === width && prev.height === height ? prev : { width, height }
      ));
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    viewObserver.current = observer;
  }, []);
  // Another thread starts without a card lying over it.
  useEffect(() => setOverviewPeek(false), [selection.sessionId]);
  // A card lying over the conversation closes on a press elsewhere and on Escape.
  useEffect(() => {
    if (!overviewPeek) return;
    const away = (event: PointerEvent) => {
      const target = event.target instanceof Element ? event.target : null;
      if (!target?.closest("[data-testid=thread-overview], [data-testid=thread-header-overview]")) setOverviewPeek(false);
    };
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") setOverviewPeek(false); };
    document.addEventListener("pointerdown", away, true);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", away, true);
      document.removeEventListener("keydown", onKey);
    };
  }, [overviewPeek]);

  const prepareDraft = useCallback(async (): Promise<string | null> => {
    if (!project) {
      pushToast("error", translate("ide_threads.connect_folder_first"));
      return null;
    }
    startingIn.current = project.id;
    if (!ownWorktree || isCloudTarget(draft.computerId)) return project.path;
    try {
      const prepared = await prepareGit(project.path, { mode: "new_worktree", branch: "", base });
      if (prepared.message) pushToast("success", prepared.message);
      return prepared.folder;
    } catch (error) {
      startingIn.current = null;
      throw error;
    }
  }, [project, ownWorktree, base, draft.computerId, pushToast]);

  // A failed first send leaves the draft a draft.
  useEffect(() => {
    if (isDraft && !activeSessionId && lastError) startingIn.current = null;
  }, [isDraft, activeSessionId, lastError]);

  // A thread switch can precede the store switching to the new timeline.
  const excerpt = chatStore(visibleChatItems);
  const preview = useQuestionPreview();
  const visibleItems = preview?.items ?? excerpt;
  const showingExcerpt = activeSessionId === selection.sessionId && visibleItems !== timeline.items;
  const timelineItems = selection.sessionId && activeSessionId !== selection.sessionId ? NO_ITEMS : timeline.items;
  const running = timelineItems.some((item) => item.type === "turn" && item.status === "running");
  const discoversSubagents = Boolean(
    session && (sessionRow?.subagent_discovery ?? DISCOVERY_FALLBACK_RUNNERS.has(sessionRunner)),
  );
  const rootThread = session?.vendor_session ?? "";
  const discovery = useSubagentDiscovery(
    discoversSubagents ? selection.sessionId ?? "" : "", rootThread, onScreen, running, timelineItems,
  );
  // Excerpts have synthetic completed turns. Attaching live children to
  // those turns would briefly mark the children as stopped.
  const parentItems = useMemo(() => withoutRecalled(showingExcerpt ? visibleItems : timelineItems, recalled),
    [showingExcerpt, visibleItems, timelineItems, recalled]);
  const announced = useMemo(() => listSubagents(parentItems), [parentItems]);
  const merged = useMemo(() => showingExcerpt ? parentItems : mergeDiscovered(parentItems, discovery.rows, rootThread),
    [showingExcerpt, parentItems, discovery.rows, rootThread]);
  const agents = useMemo(() => merged === parentItems ? announced : listSubagents(merged), [merged, parentItems, announced]);
  // Only a new card changes the parent timeline. Existing cards consume their
  // current status directly, independently of the size of the conversation.
  const recordedItems = agents.length === announced.length ? parentItems : merged;
  // A sent message shows with the keystroke; its record arrives seconds later.
  // Before its thread exists it belongs to the draft it was sent from only.
  const outboxId = selection.sessionId ?? activeSessionId;
  const items = useMemo(() => withOutbox(recordedItems, outbox, outboxId), [recordedItems, outbox, outboxId]);
  const call = useThreadCall(selection.sessionId, dialing && (dialing.from === selection.sessionId || dialing.thread === selection.sessionId) ? dialing.agent : null);
  const named = listedSession ?? session;
  const callTitle = named && !isThreadTitlePending(named) ? compactTitle(named.cli_title || named.title || "") : "";
  const voice = <ThreadVoiceButton prepareDraft={prepareDraft} onSessionCreated={rememberCreated}
    onDialing={(name) => setDialing(name === null ? null : { agent: name, from: selection.sessionId })} />;
  const draftItems = isDraft && (outboxId || startingIn.current === project?.id) ? items : NO_ITEMS;
  const agentPath = useMemo(() => (openAgent ? subagentPath(agents, openAgent) : []), [agents, openAgent]);
  const selected = agentPath.at(-1) ?? null;
  const transcript = useSubagentTranscript(discovery, selected);
  const agent = useMemo(() => withTranscript(selected, transcript.data), [selected, transcript.data]);
  const awaitingHistory = transcript.pending || transcript.failed;
  const agentItems = useMemo(() => (agent ? subagentTimeline(agent, awaitingHistory) : []), [agent, awaitingHistory]);
  const userCount = items.filter((item) => item.type === "user").length;

  // The sidebar lists the open thread's sub-agents under it — the main
  // column's thread only; a side column never overwrites or clears those rows.
  // Commit cached rows in the same frame as the conversation so the user
  // cannot click an old sibling while switching between parents.
  useLayoutEffect(() => {
    if (column) return;
    const rows: SubagentRow[] = agents.map((entry) => ({
      id: entry.id, parentId: entry.parentId, depth: entry.depth, title: entry.title,
      agentType: entry.agentType, model: entry.model, status: entry.status, waiting: entry.waiting,
      threadId: entry.block.subagent?.threadId, prepare: discovery.prepare,
    }));
    useThreadSubagentsStore.getState().publish(selection.team ? null : selection.sessionId, rows);
  }, [agents, selection.sessionId, selection.team, column, discovery.prepare]);
  useEffect(() => () => { if (!column) useThreadSubagentsStore.getState().publish(null, []); }, [column]);

  // Another thread, or a new message to the main agent, brings the main conversation back.
  useEffect(() => {
    if (column) return;
    const open = useThreadSubagentsStore.getState().open;
    if (open && open.sessionId !== selection.sessionId) useThreadSubagentsStore.getState().openAgent(open.sessionId, null);
  }, [selection.sessionId, column]);
  const sentCount = useRef(userCount);
  useEffect(() => {
    if (userCount > sentCount.current) setOpenAgent(null);
    sentCount.current = userCount;
  }, [userCount, setOpenAgent]);

  // Escape leaves a sub-agent's conversation for the one it came from.
  useEffect(() => {
    if (!openAgent || !onScreen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      const target = event.target as HTMLElement | null;
      if (target?.closest("textarea, input, [contenteditable=true], [role=dialog], [role=menu]")) return;
      const parent = agentPath.length > 1 ? agentPath[agentPath.length - 2].id : null;
      setOpenAgent(parent);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [openAgent, onScreen, agentPath]);

  const currentComputerId = (isDraft ? draft.computerId : session?.computer_id) ?? "";
  const currentIsCloud = isCloudTarget(currentComputerId);
  const [linkedRepos, setLinkedRepos] = useState<Record<string, string>>({});
  useEffect(() => {
    if (!currentIsCloud || !project) return;
    const controller = new AbortController();
    void fetchLinkedRepos(controller.signal)
      .then((links) => { if (!controller.signal.aborted) setLinkedRepos(links); })
      .catch(() => { /* best-effort */ });
    return () => controller.abort();
  }, [currentIsCloud, project?.id]);

  const threadKey = panelFolder ? JSON.stringify(["panel", project?.id, panelFolder, selection.sessionId])
    : selection.sessionId ?? `draft:${project?.id ?? ""}`;
  const handleQuote = useCallback((selectedText: string) => {
    useComposerQuotesStore.getState().addQuote(threadKey, selectedText);
  }, [threadKey]);
  const handleAskSideChat = useCallback((selectedText: string) => {
    openSideChatWithQuote(selectedText);
  }, []);
  const [forking, setForking] = useState(false);
  const canForkThread = Boolean(project && session && (sessionRow?.thread_fork?.supported ?? true));
  const canForkWorktree = Boolean(folder && !currentIsCloud);
  const turnBusy = running || Boolean((listedSession ?? session)?.pending_approvals?.length);
  const handleForkTurn = useCallback(async (turnId: string, options?: { worktree?: boolean }) => {
    if (!session || !project || forking) return;
    setForking(true);
    try {
      await forkCodingThread({
        sessionId: session.session_id,
        projectId: project.id,
        title: threadTitle(listedSession ?? session),
        worktree: options?.worktree,
        upToTurnId: turnId,
      });
    } catch (error) {
      pushToast("error", error instanceof Error ? error.message : String(error));
    } finally {
      setForking(false);
    }
  }, [session, listedSession, project, forking, pushToast]);

  // An existing session owns its checkout. Its history and composer can open
  // before the library returns. Drafts and project actions need a real project.
  if (!project && !projectsLoaded && (!session || selection.team)) {
    return <div role="status" className="flex h-full items-center justify-center gap-2 text-sm text-muted-foreground">
      <Loader2 className="h-4 w-4 animate-spin" />{t("ide_view.loading_projects")}
    </div>;
  }
  if (!project && projectsLoaded) {
    return <IdeEmptyState testId="thread-view-empty" title={t("ide_threads.connect_a_project")} body={t("ide_threads.empty_body")}
      onConnect={connectProject} onPlayground={openPlayground} playgroundBusy={playgroundBusy} />;
  }

  if (selection.team && project) {
    return (
      <Suspense fallback={null}>
        <TeamThreadView key={selection.team} team={selection.team} project={project} onScreen={onScreen} />
      </Suspense>
    );
  }

  const memberOf = selection.fromTeam || session?.team_id || "";
  const [buildBefore, buildAfter = ""] = t("ide_threads.build_in").split("{project}");
  // A call that nobody has spoken in yet still stands on the start page.
  const calling = call !== null && items.length === 0;
  const empty = (isDraft && timeline.items.length === 0) || calling;
  // The first message is on its way: the draft already reads as its conversation.
  const sendingFirst = empty && draftItems.length > 0;

  // The CLI the thread runs, whose plan usage the bar shows. A thread placed on
  // another SSH computer spends that machine's login, which this one cannot read;
  // a provider-cloud thread still uses this computer's subscription.
  const computerId = currentComputerId;
  const isCloud = currentIsCloud;
  const isRemoteComputer = Boolean(computerId) && !isCloud;
  const providerId = session?.provider ?? draft.provider;
  const activeProvider = catalog?.providers.find((row) => row.id === providerId) ?? null;
  const platform = isRemoteComputer ? "" : activeProvider?.agent ?? "";
  const cloudRepo = session?.cloud_repo ?? draft.cloudRepo ?? "";
  const cloudBranch = session?.cloud_branch ?? draft.cloudBranch ?? "";
  const effectiveCloudRepo = (cloudRepo || (project && linkedRepos[project.id]) || "").trim();
  const handleProjectPick = (id: string) => {
    void chatStore.getState().setDraft({ cloudRepo: "", cloudBranch: "" });
    useIdeThreadsStore.getState().newThread(id);
  };
  // The context ring: gated purely on the runner's capability contract (and
  // shown on any thread whose events already carry a window size, cloud/remote included).
  const contextCap = activeProvider?.context_window;
  const contextSupported = contextCap?.supported ?? true;
  const contextBreakdownSupported = !computerId && (contextCap?.breakdown ?? true);
  const contextSessionId = session && activeSessionId === session.session_id
    && ((!computerId && contextSupported) || Boolean(timeline.context?.window)) ? session.session_id : "";

  // The overview card: the main column's thread only (the side panel it leads into
  // shows that thread's folder), and only while no side panel is open.
  const overviewFits = overviewFit(viewBox.width);
  const overviewAvailable = !column && Boolean(session) && !empty && !sidePanelOpen;
  const overviewShown = overviewAvailable && (overviewFits.beside ? !overviewHidden : overviewPeek);
  const overviewInset = overviewShown && overviewFits.beside ? overviewFits.inset : 0;
  const toggleOverview = () => {
    if (overviewFits.beside) useThreadOverviewStore.getState().setHidden(!overviewHidden);
    else setOverviewPeek(!overviewPeek);
  };
  const overviewMaxHeight = Math.max(OVERVIEW_MIN_HEIGHT_PX,
    viewBox.height - BAR_PX * (memberOf ? 2 : 1) - 2 * OVERVIEW_GAP_PX);

  // The bar tucks under the composer card, so it must come right after it.
  const strip = project && <ThreadBranchBar fixedFolder={Boolean(panelFolder)} caption={!column && onScreen && !covered && !computerId && (isDraft || Boolean(session))} folder={folder} project={project} projects={visible}
    onProject={handleProjectPick} onConnect={connectProject}
    remoteSessionId={isRemoteComputer ? session?.session_id : undefined}
    computerId={computerId} provider={activeProvider} platform={platform} contextSessionId={contextSessionId} context={timeline.context}
    contextBreakdownSupported={contextBreakdownSupported}
    onComputer={(nextComputerId) => {
      const nextCloud = isCloudTarget(nextComputerId);
      void chatStore.getState().setDraft({
        computerId: nextComputerId,
        ...(nextCloud && !cloudRepo && linkedRepos[project.id] ? { cloudRepo: linkedRepos[project.id] } : {}),
      });
    }}
    cloudRepo={effectiveCloudRepo}
    onCloudRepo={(repo) => void chatStore.getState().setDraft({ cloudRepo: repo, cloudBranch: "" })}
    cloudBranch={cloudBranch}
    onCloudBranch={(branch) => void chatStore.getState().setDraft({ cloudBranch: branch })}
    draft={isDraft} checkout={ownWorktree ? "worktree" : "current"} worktreeOnly={also.count > 0} onRepo={setInRepo} onCheckout={setCheckout} base={base} onBase={setBase} locked={running}
    pendingMove={session?.pending_move ?? ""} />;

  return <div ref={viewRoot} className="relative flex h-full min-h-0 flex-col" data-testid="thread-view" data-find-scope="">
    {memberOf && project && <BackToTeam teamId={memberOf} projectId={project.id} />}
    {!panelFolder && session && project && !empty && <ThreadHeader session={session} projectId={project.id} folder={folder} workspaceId={activeWorkspaceId}
      overview={overviewAvailable ? { shown: overviewShown, onToggle: toggleOverview } : undefined} />}
    {/* No height of its own: the card hangs from the title bar's lower edge, over the column's right margin. */}
    {session && overviewShown && <div className="relative z-20 h-0 shrink-0">
      <ThreadOverview sessionId={session.session_id} updatedMs={session.updated_ms} folder={folder} workspaceId={activeWorkspaceId}
        items={items} running={running} onScreen={onScreen} floating={!overviewFits.beside} maxHeight={overviewMaxHeight}
        onHide={toggleOverview} onNavigate={() => setOverviewPeek(false)} />
    </div>}
    {empty && project
      // One tree for both looks: the composer keeps its words, files and errors if the send fails.
      ? <div className={sendingFirst ? "flex min-h-0 flex-1 flex-col pt-9" : "flex min-h-0 flex-1 flex-col items-center justify-center px-6 pb-16"}>
        {sendingFirst ? <ThreadTimeline items={draftItems} sessionId={null} bottomInset={0} folder={folder} /> : <h2 className={cn("font-display-serif text-center text-[32px] font-normal leading-tight tracking-tight text-foreground-strong transition-transform duration-300 ease-out motion-reduce:transition-none sm:text-[38px]", panelFolder && "text-2xl sm:text-2xl [overflow-wrap:anywhere]", calling && "-translate-y-12")}>
          {buildBefore}
          {panelFolder ? <span>{project.name}</span> : <button ref={projectAnchor} type="button" aria-haspopup="menu" aria-expanded={projectMenu} onClick={() => setProjectMenu(!projectMenu)}
            className="inline-flex items-center gap-1 rounded-lg px-1.5 font-normal text-foreground-strong underline decoration-border-strong underline-offset-4 transition-colors hover:bg-secondary/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            data-testid="thread-project-picker">
            {isCloud && effectiveCloudRepo ? effectiveCloudRepo : project.name}<ChevronDown aria-hidden className="h-5 w-5 text-muted-foreground" />
          </button>}{buildAfter}
        </h2>}
        <ThreadPopover anchor={projectAnchor} open={projectMenu} onClose={() => setProjectMenu(false)} label={t("ide_threads.projects")} width={260}>
          <div role="menu">
            {visible.map((entry) => <ThreadMenuItem key={entry.id} label={entry.name} selected={entry.id === project.id}
              hint={entry.id === project.id ? <Check className="h-3.5 w-3.5" /> : undefined}
              onSelect={() => { setProjectMenu(false); handleProjectPick(entry.id); }} />)}
            <ThreadMenuItem icon={<FolderPlus className="h-3.5 w-3.5" />} label={t("ide_threads.connect_another")} onSelect={() => { setProjectMenu(false); connectProject(); }} />
          </div>
        </ThreadPopover>
        {!sendingFirst && !calling && draftGroup && <DraftGroup groupId={draftGroup} projectId={project.id} />}
        <div className={sendingFirst ? "selection-text-only w-full px-5 pb-4 pt-6" : "selection-text-only mt-7 w-full"}>
          {calling ? <ThreadCallBar {...call} threadId={selection.sessionId ?? ""} title={callTitle} draftKey={threadKey} strip={strip} opening />
            : <ThreadComposer threadKey={threadKey} prepareDraft={prepareDraft} onSessionCreated={rememberCreated} autoFocusNonce={focusNonce + (onScreen ? 1 : 0)} strip={strip} tray={also.tray} fanOut={also} onScreen={onScreen} handover={voice} />}
        </div>
      </div>
      : <MagicWords.Provider value={magicWords}><SlashCommands.Provider value={slashCommands}><OpenSubagent.Provider value={setOpenAgent}><PrepareSubagent.Provider value={discovery.prepare}>
      <CurrentSubagents.Provider value={agent ? null : agents}>
        <ThreadImageFolder.Provider value={!computerId && !showingExcerpt && session?.session_id === activeSessionId ? session?.cwd ?? "" : ""}>
        {agent
          ? <ThreadTimeline key="subagent" items={agentItems} showTaskFirst={!!(agent.prompt || agent.promptEncrypted)} sessionId={`agent:${JSON.stringify([selection.sessionId, agent.id])}`} bottomInset={composerHeight} rightInset={overviewInset} folder={folder}
            onQuote={handleQuote}
            onAskSideChat={handleAskSideChat}
            lead={<SubagentHeader entry={agent} path={agentPath} onOpen={setOpenAgent} canDiscover={discoversSubagents} pending={transcript.pending} retry={transcript.failed ? transcript.retry : undefined} />} />
          : <ImageEditContext.Provider value={selection.sessionId && selection.sessionId === activeSessionId && !showingExcerpt ? { store: chatStore, sessionId: selection.sessionId } : null}>
          <ThreadTimeline items={items} opening={showingExcerpt} sessionId={selection.sessionId} bottomInset={composerHeight} rightInset={overviewInset} folder={folder}
            onQuote={handleQuote}
            onAskSideChat={handleAskSideChat}
            onFork={canForkThread ? handleForkTurn : undefined}
            forkDisabled={forking || showingExcerpt}
            revertDisabled={turnBusy || forking || showingExcerpt}
            canForkWorktree={canForkWorktree} />
          </ImageEditContext.Provider>}
        </ThreadImageFolder.Provider>
        {/* The conversation fades out over the top padding only: whatever stands
            above the composer card (the follow-up pick, waiting messages, the
            sub-agent dock) has a solid ground, and no line shows through it. */}
        <div ref={composerBox} style={overviewInset ? { paddingRight: `calc(1.25rem + ${overviewInset}px)` } : undefined}
          className="selection-text-only pointer-events-none absolute inset-x-0 bottom-0 bg-gradient-to-t from-background from-[length:calc(100%-1.5rem)] to-transparent px-5 pb-4 pt-6">
          <div className="selection-text-only pointer-events-auto">
            {session && isCloud && activeProvider?.cloud && (
              <ThreadCloudBar key={session.session_id} session={session} cloud={activeProvider.cloud} running={running}
                onContinueHere={() => void chatStore.getState().setDraft({ computerId: "" })} />
            )}
            <ThreadHandoff key={threadKey} sid={session?.computer_id ? "" : selection.sessionId ?? ""} running={running}>
            {call ? <ThreadCallBar {...call} threadId={selection.sessionId ?? ""} title={callTitle} draftKey={threadKey} strip={strip} />
            : <ThreadComposer threadKey={threadKey} prepareDraft={prepareDraft} onSessionCreated={rememberCreated} autoFocusNonce={focusNonce} strip={strip} onScreen={onScreen}
              subagentModel={agent?.model ?? ""}
              handover={<>{voice}{session && project && <ThreadHandoverChip session={session} projectId={project.id} title={session.title || project.name} folder={folder} timeline={timeline} locked={running} />}</>}
              tray={<SubagentDock entries={agents} openId={agent ? agent.id : null} onOpen={setOpenAgent} />} />}
            </ThreadHandoff>
          </div>
        </div>
      </CurrentSubagents.Provider>
      </PrepareSubagent.Provider></OpenSubagent.Provider></SlashCommands.Provider></MagicWords.Provider>}
  </div>;
}

/** The sidebar group a new chat starts in, and the way out of it. */
function DraftGroup({ groupId, projectId }: { groupId: string; projectId: string }) {
  const t = useT();
  const group = useThreadGroupsStore((state) => state.groups.find((entry) => entry.group_id === groupId));
  if (!group) return null;
  return <p data-testid="thread-draft-group" className="mt-3 flex max-w-full items-center gap-1.5 text-sm text-muted-foreground">
    <ThreadGroupIcon group={group} />
    <span className="truncate">{fill(t("ide_threads.groups.in_group"), { group: group.name })}</span>
    <button type="button" aria-label={t("ide_threads.groups.leave_draft")} title={t("ide_threads.groups.leave_draft")}
      onClick={() => useIdeThreadsStore.getState().newThread(projectId)}
      className="rounded p-0.5 hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
      <X aria-hidden className="h-3.5 w-3.5" />
    </button>
  </p>;
}

/**
 * A team member's own thread leads back to its team: the members are kept out
 * of the thread list, so without this line the team could not be reached
 * from here again.
 */
function BackToTeam({ teamId, projectId }: { teamId: string; projectId: string }) {
  const t = useT();
  const title = useTeamThreads().data?.find((row) => row.team_id === teamId)?.title ?? "";
  return <div className="flex h-9 shrink-0 items-center border-b border-border px-3" data-testid="thread-back-to-team">
    <button type="button" onClick={() => useIdeThreadsStore.getState().openTeam(teamId, projectId)}
      className="flex min-w-0 items-center gap-1.5 rounded-md px-1.5 py-1 text-sm text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
      <ArrowLeft aria-hidden className="h-3.5 w-3.5 shrink-0" />
      <span className="truncate">{title ? fill(t("team_threads.room.back_named"), { title }) : t("team_threads.room.back")}</span>
    </button>
  </div>;
}
