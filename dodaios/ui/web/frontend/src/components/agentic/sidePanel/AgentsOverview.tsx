import { showCodingThreads } from "@/components/agentic/threads/openCodingThread";
import { lazy, Suspense, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";
import { Archive, Box, ChevronDown, ChevronRight, Columns3, Folder, GitBranch, Hourglass, Loader2, Plus, Search, SquareTerminal, X } from "lucide-react";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { stopIdeRuntime, type IdeProject, type WorkspacePaneRow } from "@/lib/agenticIdeApi";
import type { AgentChatSession } from "@/lib/agentChatApi";
import { isWindowPaused } from "@/lib/windowActivity";
import { useEventStore } from "@/store/events";
import { useIdeChatStore } from "@/store/ideChat";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useThreadSubagentsStore } from "@/store/threadSubagents";
import { useWorkspacePanes, useWorkspacePanesStore } from "@/store/workspacePanes";
import { usePaneReviewsStore } from "@/store/paneReviews";
import { paneTitleFrom, recapsFor, usePaneRecapPoll, usePaneRecapsStore } from "@/store/paneRecaps";
import { AgentMark } from "@/components/agentic/AgentMark";
import { GitHubIcon } from "../GitHubIcon";
import { gitHubTargetId, peekGitHubReading, threadGitHubTarget, useGitHubReadings, type GitHubTarget } from "../useSessionGitHub";
import { PULL_REQUEST_LOOK, type ThreadPullRequest } from "../threads/ThreadPullRequests";
import { isInside, projectIdFor, shortAge, threadActivity, threadOrderMs, threadStatus, threadTitle, threadWorktree, useThreadChatStore } from "../threads/threadModel";
import { openLink } from "./browser/ideBrowserLinks";
import { agentSearchDocument, type AgentSearchDocument } from "./agentSearch";
import { useAgentSearch } from "./useAgentSearch";
import { dotKindFor, folderAgents, stateKeyFor } from "./agentStatus";
import {
  BOARD_COLUMNS,
  BOARD_TONE_TEXT as TONE_TEXT,
  boardFit,
  boardVerdict,
  gitHubSettled,
  isActive,
  sortBoardItems,
  type BoardActivity,
  type BoardColumn,
  type BoardFit,
  type BoardItem,
  type BoardVerdict,
} from "./agentBoard";
import type { SimAgent } from "./sim/simLayout";

/** Finished agents the simulation keeps at its last station, newest first. */
const SIM_FINISHED = 12;

// The 3D scene and its renderer load only when the simulation is opened.
const AgentSimulation = lazy(() => import("./sim/AgentSimulation"));

/** How often the "3m" readings move on; state changes arrive live anyway. */
const CLOCK_TICK_MS = 15_000;
/** How often the thread list is read while the thread sidebar is not there to do it. */
const THREADS_POLL_MS = 6_000;
/** Threads the board starts with, newest first; the rest wait behind "Show older". */
const SHOWN_THREADS = 40;
/** Pull requests a card names before it counts the rest. */
const SHOWN_REQUESTS = 4;
const FOCUS_RING = "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

function useClock(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (!document.hidden && !isWindowPaused()) setNow(Date.now());
    }, CLOCK_TICK_MS);
    return () => window.clearInterval(timer);
  }, []);
  return now;
}

/** How the columns fit the element's width. */
function useBoardFit(): [RefObject<HTMLElement>, BoardFit] {
  const ref = useRef<HTMLElement>(null);
  const [fit, setFit] = useState<BoardFit>("roomy");
  useLayoutEffect(() => {
    const node = ref.current;
    if (!node || typeof ResizeObserver === "undefined") return;
    const measure = () => setFit(boardFit(node.clientWidth));
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  return [ref, fit];
}

/** Which agents the board lists: the project in view, or every project. */
export type BoardScope = "project" | "all";

// v3: the board lists a project's threads too, so the choice is between
// projects and no longer between one workspace and its folder.
const SCOPE_KEY = "jarvis.agenticIde.agentsScope.v3";
const SCOPES: readonly BoardScope[] = ["project", "all"];

function storedScope(): BoardScope {
  try {
    return localStorage.getItem(SCOPE_KEY) === "all" ? "all" : "project";
  } catch {
    return "project";
  }
}

function useBoardScope(): [BoardScope, (scope: BoardScope) => void] {
  const [scope, setScope] = useState<BoardScope>(storedScope);
  const choose = (next: BoardScope) => {
    setScope(next);
    try {
      localStorage.setItem(SCOPE_KEY, next);
    } catch {
      /* a convenience only: the filter still works for this session */
    }
  };
  return [scope, choose];
}

/** How the agents are shown: as cards in columns, or as figures on a floor. */
export type BoardView = "board" | "simulation";

const VIEW_KEY = "jarvis.agenticIde.agentsView.v1";
const VIEWS: readonly { view: BoardView; icon: typeof Box }[] = [
  { view: "board", icon: Columns3 },
  { view: "simulation", icon: Box },
];

function useBoardView(): [BoardView, (view: BoardView) => void] {
  const [view, setView] = useState<BoardView>(() => {
    try {
      return localStorage.getItem(VIEW_KEY) === "simulation" ? "simulation" : "board";
    } catch {
      return "board";
    }
  });
  const choose = (next: BoardView) => {
    setView(next);
    try {
      localStorage.setItem(VIEW_KEY, next);
    } catch {
      /* a convenience only: the choice still holds for this session */
    }
  };
  return [view, choose];
}

const COLUMN_DOT: Record<BoardColumn, string> = {
  building: "bg-accent",
  waiting: "bg-[#bf3989] dark:bg-[#f778ba]",
  needs: "bg-warning",
  ready: "bg-success",
};

/** The edge of a card whose agent works, waits, asks or failed. */
const ACTIVE_EDGE: Record<BoardActivity, string> = {
  working: "border-accent/50 bg-accent/[0.03] hover:border-accent/70 hover:bg-accent/[0.06]",
  waiting: "border-[#bf3989]/40 hover:border-[#bf3989]/60 dark:border-[#f778ba]/35 dark:hover:border-[#f778ba]/55",
  attention: "border-warning/60 bg-warning/[0.04] hover:border-warning/80 hover:bg-warning/[0.07]",
  failed: "border-destructive/50 hover:border-destructive/70",
  idle: "",
};

interface Row {
  item: BoardItem;
  verdict: BoardVerdict;
}

/** One line under a card's title: a small mark, then where the work lives. */
function MetaLine({ icon, text, testId }: { icon: ReactNode; text: string; testId?: string }) {
  return <span data-testid={testId} className="flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground">
    <span aria-hidden className="flex h-3.5 w-3.5 shrink-0 items-center justify-center">{icon}</span>
    <span className="min-w-0 truncate">{text}</span>
  </span>;
}

/** A pull request on a card: GitHub's symbol in GitHub's colour and its number; a click opens it. */
function RequestChip({ request }: { request: ThreadPullRequest }) {
  const t = useT();
  const look = PULL_REQUEST_LOOK[request.state];
  const sized = request.additions > 0 || request.deletions > 0;
  const about = [request.title, t(look.label), sized ? `+${request.additions} −${request.deletions}` : ""].filter(Boolean).join(" · ");
  return <button type="button" disabled={!request.url} title={about}
    aria-label={`#${request.number} · ${t(look.label)}${request.title ? ` · ${request.title}` : ""}`}
    data-testid={`ide-agent-pr-${request.number}`} data-state={request.state}
    // WebView2 drops target=_blank: the IDE's Browser tab opens it.
    onClick={() => { if (request.url) void openLink(request.url); }}
    className={cn(
      "relative z-10 -mx-1 flex items-center gap-1 rounded px-1 text-xs font-medium tabular-nums text-foreground-secondary transition-colors",
      "hover:bg-muted hover:text-foreground disabled:cursor-default", FOCUS_RING,
    )}>
    <GitHubIcon name={look.icon} width={14} height={14} className={cn("shrink-0", look.tone)} />
    #{request.number}
  </button>;
}

/**
 * What every coding agent of a project is doing, as a board.
 *
 * The side panel's Agents tab. Each thread and each terminal agent is a card:
 * its coding CLI's mark, its goal, the branch or pull requests its work lives
 * in, and a footer with its state and when it last moved. The cards stand in
 * four columns that say what the agent does right now (see `agentBoard`):
 * Building, Waiting, Needs you, Ready; merged work folds into "Finished" at
 * the foot after a day. A click on a card opens its thread or its terminal
 * where the open thread is, and moves no card; in the grid it brings the
 * terminal forward. A click on a pull request opens it. A switch at the top
 * picks the project in view (the default) or every project.
 */
export function AgentsOverview() {
  const t = useT();
  const now = useClock();
  const [boardRef, fit] = useBoardFit();
  const wide = fit !== "stacked";
  const [scope, setScope] = useBoardScope();
  const [view, setView] = useBoardView();
  const [query, setQuery] = useState("");
  const [showOlder, setShowOlder] = useState(false);
  const [finishedOpen, setFinishedOpen] = useState(false);
  const [confirmStop, setConfirmStop] = useState(false);
  const [stopping, setStopping] = useState(false);

  const projects = useIdeProjectsStore((state) => state.projects);
  const activeWorkspaceId = useIdeProjectsStore((state) => state.activeWorkspaceId);
  const requestRefresh = useIdeProjectsStore((state) => state.requestRefresh);
  const connectProject = useIdeProjectsStore((state) => state.connectProject);
  const requestPane = useIdeChatStore((state) => state.requestPane);
  const spotlight = useIdeSidePanelStore((state) => state.spotlight);
  const setSpotlight = useIdeSidePanelStore((state) => state.setSpotlight);
  const pushToast = useEventStore((state) => state.pushToast);
  const panes = useWorkspacePanes();
  const panesLoaded = useWorkspacePanesStore((state) => state.loaded);
  usePaneRecapPoll();
  const recapWorkspaceId = usePaneRecapsStore((state) => state.workspaceId);
  const recapsByName = usePaneRecapsStore((state) => state.byName);
  const recapsByWorkspace = usePaneRecapsStore((state) => state.byWorkspace);
  const recaps = useMemo(
    () => ({ workspaceId: recapWorkspaceId, byName: recapsByName, byWorkspace: recapsByWorkspace }),
    [recapWorkspaceId, recapsByName, recapsByWorkspace],
  );
  const reviewed = usePaneReviewsStore((state) => state.reviewed);
  const markReviewed = usePaneReviewsStore((state) => state.markReviewed);

  const sessions = useThreadChatStore((state) => state.sessions);
  const catalog = useThreadChatStore((state) => state.catalog);
  const activeSessionId = useThreadChatStore((state) => state.activeSessionId);
  const layout = useIdeThreadsStore((state) => state.layout);
  const selection = useIdeThreadsStore((state) => state.selection);
  const openPane = useIdeThreadsStore((state) => state.pane);
  const projectOf = useIdeThreadsStore((state) => state.projectOf);
  const seen = useIdeThreadsStore((state) => state.seen);
  const archived = useIdeThreadsStore((state) => state.archived);

  // The thread sidebar keeps the thread list fresh while it is on screen; in
  // the grid layout nobody else does, so the board reads it itself.
  useEffect(() => {
    const store = useThreadChatStore.getState();
    if (!store.catalog || store.catalogStale) void store.loadCatalog();
    if (layout === "threads" && store.sessions.length > 0) return;
    void store.loadSessions();
    if (layout === "threads") return;
    const timer = window.setInterval(() => {
      if (!document.hidden && !isWindowPaused()) void useThreadChatStore.getState().loadSessions();
    }, THREADS_POLL_MS);
    return () => window.clearInterval(timer);
  }, [layout]);

  const visible = projects.filter((project) => !project.archived && !project.scratch);
  const projectById = (id: string | null | undefined) => visible.find((project) => project.id === id) ?? null;
  const workspaceProject = visible.find((project) => project.workspaces.some((workspace) => workspace.id === activeWorkspaceId)) ?? null;
  // The project in view: the open thread's in the thread layout, the front workspace's in the grid.
  const home = (layout === "threads"
    ? projectById(selection.projectId) ?? workspaceProject
    : workspaceProject ?? projectById(selection.projectId)) ?? null;
  const projectOfPane = (pane: WorkspacePaneRow): IdeProject | null =>
    visible.find((project) => project.workspaces.some((workspace) => workspace.id === pane.workspace_id))
    ?? visible.find((project) => Boolean(project.path) && isInside(pane.folder, project.path)) ?? null;

  const agentOf = new Map<string, { agent: string; label: string }>();
  for (const provider of catalog?.providers ?? []) {
    if (provider.agent) agentOf.set(provider.id, { agent: provider.agent, label: provider.label });
  }

  // Shell panes are not agents, and archived panes and threads are out of every list.
  const agentPanes = panes.filter((pane) => !pane.archived && pane.agent !== "shell");
  const panesIn: Record<BoardScope, WorkspacePaneRow[]> = {
    // Before the projects are known, the front workspace's folder stands in for its project.
    project: home ? agentPanes.filter((pane) => projectOfPane(pane)?.id === home.id) : folderAgents(panes, activeWorkspaceId),
    all: agentPanes,
  };
  const threads = sessions
    .filter((session) => !session.team_id && !(session.session_id in archived))
    .map((session) => ({ session, project: projectById(projectIdFor(session, visible, projectOf)) }))
    .filter((entry): entry is { session: AgentChatSession; project: IdeProject } => entry.project !== null)
    .sort((a, b) => threadOrderMs(b.session) - threadOrderMs(a.session));
  const threadsIn: Record<BoardScope, typeof threads> = {
    project: home ? threads.filter((entry) => entry.project.id === home.id) : [],
    all: threads,
  };
  const scopedPanes = panesIn[scope];
  const scopedThreads = threadsIn[scope];
  // With a terminal agent in front of it, no thread is the one on screen.
  const openSessionId = openPane ? null : selection.sessionId ?? activeSessionId;
  const waitingOn = (session: AgentChatSession) =>
    Boolean(session.pending_questions?.length) || Boolean(session.pending_approvals?.length);
  // A card the last turn left open: an end-of-turn question or a plan to decide on.
  const leftOpen = (session: AgentChatSession) => session.needs === "question" || session.needs === "plan";

  const paneTitle = (pane: WorkspacePaneRow) => paneTitleFrom(recapsFor(recaps, pane.workspace_id)?.[pane.name], pane);
  const documents: AgentSearchDocument[] = [
    ...scopedPanes.map((pane) => ({ ...agentSearchDocument(pane, paneTitle(pane)), id: `pane:${pane.history_id}` })),
    ...scopedThreads.map(({ session }) => ({
      id: `thread:${session.session_id}`,
      texts: [...new Set([threadTitle(session), session.preview ?? ""].map((text) => text.trim().slice(0, 1000)))].filter(Boolean),
    })),
  ];
  const searching = query.trim().length > 0;
  const search = useAgentSearch(query, documents);
  const matchRank = new Map(search.matches.map((match, index) => [match.id, index]));

  // A long project starts with its newest threads; one that works or asks is never left out.
  const listedThreads = searching
    ? scopedThreads.filter(({ session }) => matchRank.has(`thread:${session.session_id}`))
    : showOlder
      ? scopedThreads
      : scopedThreads.filter(({ session }, index) => index < SHOWN_THREADS || session.running || waitingOn(session) || leftOpen(session));
  const older = scopedThreads.length - listedThreads.length;
  const listedPanes = searching ? scopedPanes.filter((pane) => matchRank.has(`pane:${pane.history_id}`)) : scopedPanes;

  const paneTarget = (pane: WorkspacePaneRow): GitHubTarget => ({ key: pane.workspace_id, pane: pane.name });
  const threadTarget = (session: AgentChatSession): GitHubTarget => {
    const target = threadGitHubTarget(session.session_id);
    const quiet = gitHubSettled(
      { running: Boolean(session.running), waiting: waitingOn(session), updatedMs: session.updated_ms },
      peekGitHubReading(target),
    );
    return { ...target, quiet };
  };
  const targets = [...listedPanes.map(paneTarget), ...listedThreads.map(({ session }) => threadTarget(session))];
  const readings = useGitHubReadings(targets);
  const statusOf = (target: GitHubTarget) => readings.get(gitHubTargetId(target))?.status ?? null;

  const items: BoardItem[] = [
    ...listedThreads.map(({ session, project }): BoardItem => {
      // The same reading of the thread as its sidebar row, so the two never disagree.
      const doing = threadActivity(session, seen, openSessionId);
      const waits = session.waiting_on ?? [];
      const [activity, activityKey]: [BoardActivity, string] =
        doing === "question" || doing === "reply" ? ["attention", "status.needs_answer"]
        : doing === "approval" ? ["attention", "status.needs_approval"]
        : doing === "access" ? ["attention", "status.needs_access"]
        : doing === "waiting" ? ["waiting", "status.waiting"]
        : doing === "resumes" ? ["waiting", "status.resumes"]
        : doing === "running" ? ["working", "status.working"]
        : doing === "plan" ? ["attention", "status.needs_plan"]
        : doing === "failed" ? ["failed", "state.failed"]
        : ["idle", doing === "unseen" ? "status.new_reply"
          : session.outcome === "done" ? "state.done"
          : session.outcome === "cancelled" ? "state.stopped" : "status.idle"];
      const mark = agentOf.get(session.provider);
      return {
        id: `thread:${session.session_id}`,
        kind: "thread",
        title: threadTitle(session),
        agent: mark?.agent ?? "",
        agentLabel: mark?.label ?? session.provider,
        activity,
        activityKey,
        waitingOn: activity === "waiting" ? waits : [],
        news: threadStatus(session, seen, openSessionId) === "unseen",
        project: scope === "all" ? project.name : "",
        place: threadWorktree(session.cwd, project.path) ?? "",
        status: statusOf(threadGitHubTarget(session.session_id)),
        atMs: threadOrderMs(session),
        movedMs: session.updated_ms,
        thread: {
          sessionId: session.session_id, projectId: project.id, startedBy: session.started_by ?? "",
          // A thread whose turn is over can leave the board; one that works or asks stays where it is seen.
          canArchive: !session.running && !waitingOn(session),
        },
      };
    }),
    ...listedPanes.map((pane): BoardItem => {
      const kind = dotKindFor(pane);
      const waits = kind === "working" || kind === "idle" ? pane.waiting_on ?? [] : [];
      const activity: BoardActivity = kind === "waiting" ? "attention" : kind === "error" ? "failed"
        : waits.length > 0 ? "waiting" : kind;
      const cli = pane.display_name || pane.agent;
      const seenAt = reviewed[pane.history_id];
      return {
        id: `pane:${pane.history_id}`,
        kind: "pane",
        title: paneTitle(pane) || cli,
        agent: pane.agent,
        agentLabel: cli,
        activity,
        activityKey: activity === "waiting" ? "status.waiting" : `state.${stateKeyFor(pane, kind)}`,
        waitingOn: waits,
        // A finished job nobody has looked at since it settled.
        news: activity === "idle" && pane.worked && !(seenAt !== undefined && seenAt >= (pane.activity_since || 0)),
        project: scope === "all" ? projectOfPane(pane)?.name ?? "" : "",
        place: [pane.workspace_name, pane.name].filter(Boolean).join(" · "),
        status: statusOf(paneTarget(pane)),
        atMs: (pane.last_output_at || pane.activity_since || pane.started_at || 0) * 1000,
        movedMs: Math.max(pane.last_output_at || 0, pane.activity_since || 0, pane.started_at || 0) * 1000,
        pane,
      };
    }),
  ];
  const rows: Row[] = sortBoardItems(items).map((item) => ({ item, verdict: boardVerdict(item, now) }));
  const columns: Record<BoardColumn, Row[]> = { building: [], waiting: [], needs: [], ready: [] };
  const finished: Row[] = [];
  for (const row of rows) (row.verdict.place === "finished" ? finished : columns[row.verdict.place]).push(row);
  finished.sort((a, b) => b.item.atMs - a.item.atMs);
  const matches = searching
    ? [...rows].sort((a, b) => (matchRank.get(a.item.id) ?? 0) - (matchRank.get(b.item.id) ?? 0))
    : [];

  const open = ({ item }: Row) => {
    if (item.thread) {
      // The thread's own conversation, not a sub-agent's that was open in it.
      useThreadSubagentsStore.getState().openAgent(item.thread.sessionId, null);
      useIdeThreadsStore.getState().openThread(item.thread.sessionId, item.thread.projectId);
      // The thread view, also when the board stands beside the terminal grid.
      showCodingThreads();
    } else if (item.pane) {
      const { history_id: historyId, workspace_id: workspaceId, name } = item.pane;
      markReviewed(historyId);
      if (layout === "threads") {
        // It opens where the thread is; the layout stays as it is.
        useIdeThreadsStore.getState().openPane({ historyId, workspaceId, name });
      } else {
        setSpotlight({ workspaceId, pane: name });
        requestPane(workspaceId, name);
      }
    }
  };
  /** The card of what is on screen: one card at most in the thread layout. */
  const isOpen = (item: BoardItem): boolean => {
    if (layout !== "threads") {
      return spotlight !== null && spotlight.workspaceId === item.pane?.workspace_id && spotlight.pane === item.pane?.name;
    }
    if (openPane) return item.pane?.history_id === openPane.historyId;
    return item.thread !== undefined && item.thread.sessionId === selection.sessionId;
  };
  /** The footer's words; a card that waits says what for. */
  const stateWords = ({ item, verdict }: Row) =>
    item.activity !== "waiting" || item.waitingOn.length === 0 ? t(`ide_side_panel.agents.${verdict.label}`)
    : item.waitingOn.length === 1 ? fill(t("ide_side_panel.agents.status.waiting_for"), { task: item.waitingOn[0] })
    : fill(t("ide_side_panel.agents.status.waiting_for_many"), { count: String(item.waitingOn.length) });
  // The simulation's path ends at Finished, so finished work stays on the
  // floor: the newest of it, or the last station would outgrow the others.
  // A failure that was put away did not get there, so it is left out.
  const shownFinished = new Set(finished.filter((row) => row.item.activity !== "failed").slice(0, SIM_FINISHED).map((row) => row.item.id));
  const simAgents: SimAgent[] = view !== "simulation" ? [] : rows.flatMap((row) => {
    const { item, verdict } = row;
    return verdict.place === "finished" && !shownFinished.has(item.id) ? [] : [{
      id: item.id,
      agent: item.agent,
      agentLabel: item.agentLabel,
      title: item.title,
      place: verdict.place,
      activity: item.activity,
      stateLabel: stateWords(row),
    }];
  });
  const selectedId = rows.find(({ item }) => isOpen(item))?.item.id ?? null;
  const openById = (id: string) => {
    const row = rows.find((entry) => entry.item.id === id);
    if (row) open(row);
  };
  const startThread = () => {
    const target = home ?? visible.find((project) => project.pinned) ?? visible[0];
    if (!target) { connectProject(); return; }
    useIdeThreadsStore.getState().newThread(target.id);
    showCodingThreads();
  };

  const card = (row: Row, tight = false) => {
    const { item, verdict } = row;
    const selected = isOpen(item);
    const stateLabel = stateWords(row);
    const requests = verdict.requests.slice(0, SHOWN_REQUESTS);
    const branch = verdict.branch || (item.kind === "thread" ? item.place : "");
    return (
      <li key={item.id} data-testid="ide-agent-card" data-item={item.id} data-kind={item.kind}
        data-place={verdict.place} data-activity={item.activity}
        data-pane={item.pane?.name} data-workspace={item.pane?.workspace_id}
        className={cn(
          "group relative flex flex-col rounded-lg border bg-card text-left transition-[border-color,background-color] duration-150 motion-reduce:transition-none",
          selected ? "border-accent bg-accent/[0.06]"
            : isActive(item) ? ACTIVE_EDGE[item.activity]
            : "border-border/70 hover:border-border hover:bg-muted/40",
        )}>
        <div className={cn("flex flex-1 flex-col gap-1.5 pb-2.5", tight ? "px-2 pt-2.5" : "px-3 pt-3")}>
          <div className={cn("flex min-w-0 items-start", tight ? "gap-1.5" : "gap-2.5")}>
            <span className={cn("mt-px flex shrink-0 items-center justify-center", tight ? "h-4 w-4" : "h-5 w-5")}>
              {item.agent
                ? <AgentMark agent={item.agent} label={item.agentLabel} variant="plain" size={tight ? "sm" : "md"} />
                : <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-muted-foreground/60" />}
            </span>
            {/* The title is the card's button; its hit area covers the whole card. */}
            <button type="button" onClick={() => open(row)} aria-current={selected ? "true" : undefined}
              aria-label={`${item.title}, ${item.agentLabel}, ${stateLabel}`} title={item.title}
              data-testid="ide-agent-title"
              className={cn(
                "min-w-0 flex-1 text-left text-sm font-semibold leading-snug text-foreground outline-none",
                "after:absolute after:inset-0 after:rounded-lg focus-visible:after:ring-2 focus-visible:after:ring-ring",
              )}>
              <span className="line-clamp-3 break-words">{item.title}</span>
            </button>
          </div>
          {(item.project || item.kind === "pane" || branch || requests.length > 0) && (
            <div className={cn("flex flex-col gap-1", !tight && "pl-[30px]")}>
              {item.project && <MetaLine icon={<Folder className="h-3.5 w-3.5" strokeWidth={1.75} />} text={item.project} testId="ide-agent-project" />}
              {item.kind === "pane" && <MetaLine icon={<SquareTerminal className="h-3.5 w-3.5" strokeWidth={1.75} />} text={item.place} testId="ide-agent-terminal" />}
              {branch && <MetaLine icon={<GitBranch className="h-3.5 w-3.5" strokeWidth={1.75} />} text={branch} testId="ide-agent-branch" />}
              {requests.length > 0 && (
                <span className="flex flex-wrap items-center gap-x-3 gap-y-1" data-testid="ide-agent-prs">
                  {requests.map((request) => <RequestChip key={request.number} request={request} />)}
                  {verdict.requests.length > requests.length && (
                    <span className="text-xs tabular-nums text-muted-foreground">+{verdict.requests.length - requests.length}</span>
                  )}
                </span>
              )}
            </div>
          )}
        </div>
        <div className={cn("flex items-center justify-between gap-2 border-t border-border/60 py-1.5 text-xs", tight ? "px-2" : "px-3")}>
          <span data-testid="ide-agent-state" data-tone={verdict.tone}
            title={item.waitingOn.length > 0 ? item.waitingOn.join("\n") : undefined}
            className={cn("flex min-w-0 items-center gap-1.5 font-medium", TONE_TEXT[verdict.tone])}>
            {verdict.spin && <Loader2 aria-hidden className="h-3 w-3 shrink-0 animate-spin motion-reduce:animate-none" />}
            {item.activity === "waiting" && <Hourglass aria-hidden className="h-3 w-3 shrink-0" strokeWidth={1.75} />}
            <span className="truncate">{stateLabel}</span>
          </span>
          {item.atMs > 0 && <span className="shrink-0 tabular-nums text-muted-foreground">{shortAge(item.atMs, now)}</span>}
        </div>
        {item.thread?.canArchive && (
          <button type="button" aria-label={`${t("ide_threads.archive")}: ${item.title}`} title={t("ide_threads.archive")}
            data-testid="ide-agent-archive"
            onClick={() => useIdeThreadsStore.getState().archiveThread(item.thread!.sessionId)}
            className={cn(
              "absolute right-1.5 top-1.5 z-10 flex h-6 w-6 items-center justify-center rounded-md border border-border/70 bg-card text-muted-foreground",
              "opacity-0 transition-opacity hover:text-foreground focus-visible:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100",
              FOCUS_RING,
            )}>
            <Archive aria-hidden className="h-3.5 w-3.5" strokeWidth={1.75} />
          </button>
        )}
      </li>
    );
  };

  // Closing the app only detaches from the agents (they live in a background
  // host), so ending them is a separate, deliberate action with its own confirm.
  const stopAll = async () => {
    setStopping(true);
    try {
      await stopIdeRuntime();
      requestRefresh();
    } catch (error) {
      pushToast("error", (error as Error).message);
    } finally {
      setStopping(false);
      setConfirmStop(false);
    }
  };

  const known = home !== null || activeWorkspaceId !== null || visible.length > 0;
  const loading = !panesLoaded && sessions.length === 0;
  const busy = search.status === "loading" || search.status === "searching";

  return (
    <section ref={boardRef} data-testid="ide-workspace-agents" data-fit={fit}
      data-project={home?.id} aria-label={t("ide_side_panel.agents.aria")}
      className="flex h-full min-h-0 flex-col">
      {known && (
        <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-border/60 px-3 py-2">
          <div role="radiogroup" aria-label={t("ide_side_panel.agents.scope.aria")} data-testid="ide-agents-scope"
            className="flex shrink-0 rounded-md border border-border/60 bg-muted/40 p-0.5">
            {SCOPES.map((option) => (
              <button key={option} type="button" role="radio" aria-checked={scope === option}
                onClick={() => setScope(option)} data-testid={`ide-agents-scope-${option}`}
                title={option === "project" ? home?.name : undefined}
                className={cn(
                  "rounded px-2 py-1 text-xs font-medium transition-colors duration-150 motion-reduce:transition-none", FOCUS_RING,
                  scope === option ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground",
                )}>
                {t(`ide_side_panel.agents.scope.${option}`)}
                <span data-testid={`ide-agents-scope-count-${option}`} className="ml-1.5 tabular-nums opacity-70">
                  {panesIn[option].length + threadsIn[option].length}
                </span>
              </button>
            ))}
          </div>
          <div role="radiogroup" aria-label={t("ide_side_panel.agents.view.aria")} data-testid="ide-agents-view"
            className="flex shrink-0 rounded-md border border-border/60 bg-muted/40 p-0.5">
            {VIEWS.map(({ view: option, icon: Icon }) => (
              <button key={option} type="button" role="radio" aria-checked={view === option}
                onClick={() => setView(option)} data-testid={`ide-agents-view-${option}`}
                aria-label={t(`ide_side_panel.agents.view.${option}`)} title={t(`ide_side_panel.agents.view.${option}`)}
                className={cn(
                  "flex h-6 w-7 items-center justify-center rounded transition-colors duration-150 motion-reduce:transition-none", FOCUS_RING,
                  view === option ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground",
                )}>
                <Icon aria-hidden className="h-3.5 w-3.5" strokeWidth={1.75} />
              </button>
            ))}
          </div>
          <div role="search" title={t("ide_side_panel.agents.search.hint")}
            className="flex h-8 min-w-[140px] flex-1 items-center gap-2 rounded-md border border-border/60 bg-background px-2.5 focus-within:ring-2 focus-within:ring-ring">
            <Search aria-hidden className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
            <input type="search" value={query} maxLength={500}
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Escape" && query) {
                  event.preventDefault();
                  event.stopPropagation();
                  setQuery("");
                }
              }}
              aria-label={t("ide_side_panel.agents.search.label")}
              placeholder={t("ide_side_panel.agents.search.placeholder")}
              className="h-full min-w-0 flex-1 bg-transparent text-sm text-foreground outline-none placeholder:text-muted-foreground [&::-webkit-search-cancel-button]:hidden" />
            {query && (
              <button type="button" onClick={() => setQuery("")} aria-label={t("ide_side_panel.agents.search.clear")}
                className={cn("rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground", FOCUS_RING)}>
                <X aria-hidden className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
          <button type="button" onClick={startThread} data-testid="ide-agents-new-thread"
            className={cn(
              "flex h-8 shrink-0 items-center gap-1.5 rounded-md border border-border bg-background px-2.5 text-xs font-medium text-foreground transition-colors hover:bg-muted",
              FOCUS_RING,
            )}>
            <Plus aria-hidden className="h-3.5 w-3.5" />
            {t("ide_threads.new_thread")}
          </button>
        </div>
      )}

      {!known ? (
        <p className="px-4 py-3 text-sm text-muted-foreground">{t("ide_side_panel.agents.no_project")}</p>
      ) : searching ? (
        <div className="scrollbar-jarvis min-h-0 flex-1 overflow-y-auto p-3" aria-busy={busy}>
          <p role="status" className="mb-2 flex items-center gap-2 px-1 text-xs text-muted-foreground">
            {busy && <Loader2 aria-hidden className="h-3.5 w-3.5 shrink-0 animate-spin motion-reduce:animate-none" />}
            {search.status === "loading" ? t("ide_side_panel.agents.search.loading")
              : search.status === "searching" ? t("ide_side_panel.agents.search.searching")
              : search.status === "error" ? t("ide_side_panel.agents.search.error")
              : matches.length === 0 ? t("ide_side_panel.agents.search.empty")
              : fill(t("ide_side_panel.agents.search.results"), { count: String(matches.length) })}
          </p>
          {search.status === "error" && (
            <button type="button" onClick={search.retry}
              className={cn("mb-2 rounded-md border border-border px-3 py-1.5 text-xs text-foreground hover:bg-muted", FOCUS_RING)}>
              {t("ide_side_panel.agents.search.retry")}
            </button>
          )}
          {matches.length > 0 && (
            <ul data-testid="ide-agents-matches" className="grid grid-cols-[repeat(auto-fill,minmax(220px,1fr))] gap-2">{matches.map((row) => card(row))}</ul>
          )}
        </div>
      ) : loading ? (
        <p role="status" data-testid="ide-agents-loading" className="flex items-center gap-2 px-4 py-3 text-sm text-muted-foreground">
          <Loader2 aria-hidden className="h-4 w-4 shrink-0 animate-spin motion-reduce:animate-none" />
          {t("ide_side_panel.agents.loading")}
        </p>
      ) : view === "simulation" ? (
        <Suspense fallback={(
          <p role="status" className="flex items-center gap-2 px-4 py-3 text-sm text-muted-foreground">
            <Loader2 aria-hidden className="h-4 w-4 shrink-0 animate-spin motion-reduce:animate-none" />
            {t("ide_side_panel.agents.loading")}
          </p>
        )}>
          <AgentSimulation agents={simAgents} selectedId={selectedId} onOpen={openById}
            columnNames={{
              building: t("ide_side_panel.agents.columns.building"),
              waiting: t("ide_side_panel.agents.columns.waiting"),
              needs: t("ide_side_panel.agents.columns.needs"),
              ready: t("ide_side_panel.agents.columns.ready"),
              finished: t("ide_side_panel.agents.finished"),
            }}
            ariaLabel={t("ide_side_panel.agents.simulation.aria")}
            emptyText={t("ide_side_panel.agents.simulation.empty")}
            unavailableText={t("ide_side_panel.agents.simulation.unavailable")} />
        </Suspense>
      ) : (
        <>
          <div data-testid="ide-agents-board"
            className={cn("scrollbar-jarvis min-h-0 flex-1", wide ? "flex" : "overflow-y-auto")}>
            {BOARD_COLUMNS.map((column, index) => {
              const cards = columns[column];
              const name = t(`ide_side_panel.agents.columns.${column}`);
              return (
                <section key={column} data-testid={`ide-agents-column-${column}`} aria-label={name}
                  className={cn(wide && "flex min-h-0 min-w-0 flex-1 basis-0 flex-col", wide && index > 0 && "border-l border-border/60")}>
                  <h3 className="flex h-10 shrink-0 items-center gap-2 px-3 text-sm font-medium">
                    <span aria-hidden className={cn("h-2 w-2 shrink-0 rounded-full", COLUMN_DOT[column])} />
                    <span className={cn("min-w-0 flex-1 truncate", TONE_TEXT[column])}>{name}</span>
                    <span data-testid={`ide-agents-column-count-${column}`} className="shrink-0 text-xs tabular-nums text-muted-foreground">
                      {cards.length}
                    </span>
                  </h3>
                  {cards.length > 0 ? (
                    <ul className={cn("space-y-2 pb-3", fit === "tight" ? "px-1" : "px-2", wide && "scrollbar-jarvis min-h-0 flex-1 overflow-y-auto")}>
                      {cards.map((row) => card(row, fit === "tight"))}
                    </ul>
                  ) : wide && (
                    <p className="px-3 text-xs text-muted-foreground/80">{t(`ide_side_panel.agents.column_empty.${column}`)}</p>
                  )}
                </section>
              );
            })}
          </div>
          {finishedOpen && finished.length > 0 && (
            <div data-testid="ide-agents-finished-list" className="scrollbar-jarvis max-h-[45%] shrink-0 overflow-y-auto border-t border-border/60 p-2">
              <ul className="grid grid-cols-[repeat(auto-fill,minmax(220px,1fr))] gap-2">{finished.map((row) => card(row))}</ul>
            </div>
          )}
        </>
      )}

      {known && (
        <div data-testid="ide-agents-foot" className="flex min-h-9 shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-t border-border/60 px-3 py-1.5 text-xs text-muted-foreground">
          {!searching && finished.length > 0 && (
            <button type="button" aria-expanded={finishedOpen} onClick={() => setFinishedOpen((value) => !value)}
              data-testid="ide-agents-finished"
              className={cn("flex items-center gap-1 rounded py-0.5 pr-1 hover:text-foreground", FOCUS_RING)}>
              {finishedOpen ? <ChevronDown aria-hidden className="h-3.5 w-3.5" /> : <ChevronRight aria-hidden className="h-3.5 w-3.5" />}
              {t("ide_side_panel.agents.finished")}
              <span className="tabular-nums">{finished.length}</span>
            </button>
          )}
          {!searching && older > 0 && (
            <button type="button" onClick={() => setShowOlder(true)} data-testid="ide-agents-older"
              className={cn("rounded px-1 py-0.5 hover:text-foreground", FOCUS_RING)}>
              {fill(t("ide_side_panel.agents.show_older"), { count: String(older) })}
            </button>
          )}
          {panes.length > 0 && (
            <div data-testid="ide-agents-runtime" className="ml-auto flex items-center gap-2">
              {confirmStop ? (
                <div role="alertdialog" aria-label={t("ide_side_panel.agents.stop_all")} className="flex flex-wrap items-center gap-2">
                  <span className="text-foreground">{t("ide_side_panel.agents.stop_confirm")}</span>
                  <button type="button" disabled={stopping} onClick={() => void stopAll()} data-testid="ide-agents-stop-confirm"
                    className="rounded-md bg-destructive px-2 py-0.5 font-medium text-destructive-foreground hover:bg-destructive/90 disabled:opacity-60">
                    {t("ide_side_panel.agents.stop_confirm_yes")}
                  </button>
                  <button type="button" disabled={stopping} onClick={() => setConfirmStop(false)}
                    className="rounded-md border border-border px-2 py-0.5 text-foreground hover:bg-muted">
                    {t("ide_side_panel.agents.stop_cancel")}
                  </button>
                </div>
              ) : (
                <button type="button" onClick={() => setConfirmStop(true)} data-testid="ide-agents-stop-all"
                  title={t("ide_side_panel.agents.runtime_note")}
                  className={cn("rounded px-1 py-0.5 hover:text-destructive", FOCUS_RING)}>
                  {t("ide_side_panel.agents.stop_all")}
                </button>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
