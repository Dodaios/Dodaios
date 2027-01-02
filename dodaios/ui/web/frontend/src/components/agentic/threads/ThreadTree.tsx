import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { ArchiveRestore, Check, ChevronDown, ChevronRight, Folder, FolderOpen, FolderPlus, GitBranch, MoreHorizontal, Pin, PinOff, Plus, SquarePen, X } from "lucide-react";
import { AgentMark } from "@/components/agentic/AgentMark";
import { patchAgentChatSession, type AgentChatSession } from "@/lib/agentChatApi";
import { cloudSessionUrl, isCloudTarget, type CloudCapability } from "@/lib/agentCloudApi";
import { removeWorkspace, renameWorkspace, type IdeProject } from "@/lib/agenticIdeApi";
import { cn } from "@/lib/utils";
import { fill, useT } from "@/i18n";
import { useRunLocale } from "@/components/runs/format";
import { isWindowPaused, isWindowVisible } from "@/lib/windowActivity";
import { useEventStore } from "@/store/events";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { ChatLibraryError, deleteProject, openProject, openProjectIn, patchProject, reorderProjects, revealProject } from "@/lib/chatLibraryApi";
import { robustCopy } from "@/lib/clipboard";
import { PROJECT_DRAG_MIME, orderAfterMove, projectNeighbour, projectOrderAfterMove, reorderErrorMessage, sortByIds } from "../projectOrder";
import { cachedLaunchers, loadLaunchers, revealErrorMessage } from "../projectLaunchers";
import { IDE_SECTIONS } from "@/lib/ideSections";
import { TEAM_DRAFT, useIdeThreadsStore } from "@/store/ideThreads";
import { useTeamThreads, type TeamThreadRow } from "@/lib/teamThreadsApi";
import { openSubagentOf, useThreadSubagentsStore } from "@/store/threadSubagents";
import { IdeProjectTree } from "../IdeProjectTree";
import { ProjectMenu, type ProjectMenuActions } from "./ProjectMenu";
import { ThreadRowMenu } from "./ThreadRowMenu";
import { SubagentFoldToggle, ThreadTreeSubagents } from "./ThreadTreeSubagents";
import { REVIEW_ROW, ReviewLocation, useSidebarReview } from "./ReviewLocation";
import { useThreadMarks } from "./threadMarks";
import { ThreadPullRequests } from "./ThreadPullRequests";
import { ThreadFlagMark } from "./ThreadFlags";
import { useThreadFlagsStore } from "@/store/threadFlags";
import { hasActiveSidebarFilters, useSidebarFiltersStore } from "@/store/sidebarFilters";
import { SidebarActiveFilterBar, SidebarFilteredEmpty } from "./SidebarFilterControl";
import { matchesSidebarFilter, matchesTeamSidebarFilter } from "./sidebarFilterModel";
import { ThreadSearch } from "./ThreadSearch";
import { EnvironmentStrip } from "./EnvironmentStrip";
import { CloudMark, ForkedBadge, StartedByBadge } from "./StartedByBadge";
import { useComputerChoices } from "@/hooks/useComputers";
import { useProjectChatSidebar } from "@/store/threadActionsHost";
import { useThreadSearchStore } from "@/store/threadSearch";
import { showCodingGrid, showCodingThreads } from "./openCodingThread";
import { useIdeProjectsFeed } from "./useIdeProjectsFeed";
import { DayLine, FOCUS_RING, FOLDER_DOT, FOLDER_LABEL, HOVER_ACTION, PROJECT_ACTIONS_SHOWN, ROW, ROW_HOVER_HIDDEN, ROW_HOVER_SHOWN, SectionLabel, StatusDot, StatusLabel, StatusMark, ThreadSpinner, TITLE_INSET, dropAbove } from "./threadTreeParts";
import { TeamThreadIcon } from "./ThreadStartIcons";
import { ThreadTitleText } from "./ThreadTitleText";
import { THREAD_DRAG_MIME, THREAD_PROJECT_DRAG_MIME, projectIdFor, setDraggedThread, shortAge, threadDayBreak, threadOrderMs, threadRowState, threadTitle, threadWorktree, threadsByProject, useThreadChatStore, THREAD_ASKS, asksPerson } from "./threadModel";

/**
 * Which project folders the person opened or shut by hand. A folder nobody
 * touched is open as soon as it has threads: its rows are where a thread is
 * found, and there is no second list of them (a "Recent" group was tried for
 * half a day on 2026-12-01 and taken out again: it said everything twice).
 */
const EXPANSION_KEY = "jarvis.ide.threadExpansion.v2";
/** Threads a project shows before "Show more", in stages: each click opens the next, the last shows all. */
const FOLD_STAGES = [3, 5, 15] as const;
/** How often the list asks for fresh session rows while a coding view is in the main area. */
const POLL_MS = 4000;
/** And while another page is: the rows only carry their marks then, so they are read less often. */
const IDLE_POLL_MS = 10_000;

/** The lists a thread row can stand in; a row's menu and rename belong to the list they were opened from. */
type RowList = "project" | "pinned";
/** A row's test ids say which list it stands in; a project's own rows keep the plain ones. */
const listTag = (list: RowList) => (list === "project" ? "" : `${list}-`);

/** How long the pointer rests on a thread before it is read ahead. */
const READ_AHEAD_MS = 120;

/**
 * A thread the pointer rests on is read before the click, so it opens
 * painted rather than blank; passing over rows on the way elsewhere reads nothing.
 */
function useReadAhead() {
  const timer = useRef<number | null>(null);
  const stop = () => {
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = null;
  };
  useEffect(() => stop, []);
  return {
    start: (sessionId: string) => {
      stop();
      timer.current = window.setTimeout(() => {
        timer.current = null;
        useThreadChatStore.getState().preloadSession(sessionId);
      }, READ_AHEAD_MS);
    },
    stop,
  };
}

function readExpansion(): Record<string, boolean> {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(EXPANSION_KEY) ?? "{}");
    if (!value || typeof value !== "object" || Array.isArray(value)) return {};
    return Object.fromEntries(Object.entries(value).filter(([, open]) => typeof open === "boolean")) as Record<string, boolean>;
  } catch { return {}; /* an optional preference: the defaults stay usable */ }
}

function saveExpansion(value: Record<string, boolean>): void {
  try { localStorage.setItem(EXPANSION_KEY, JSON.stringify(value)); }
  catch { /* storage blocked — the choice holds for this session only */ }
}

/**
 * The sidebar's list under its head (`SidebarHead`), on every page: the
 * threads the person pinned (while there are any), the projects with their
 * threads, and the terminal workspaces, set apart by space and a quiet
 * heading alone. A thread is named by the title its
 * coding CLI gave the conversation and marked with that CLI's logo; its row
 * says whether it is working, waits for the person or has something new. A
 * click opens it in the main area, whatever was there.
 *
 * A project row opens and folds; open (as it is until the person shuts it) it
 * lists its own threads, newest activity first, three before "Show more"
 * (then five, fifteen, all),
 * and its "+" starts a new thread in it. A thread dragged onto the thread
 * view opens side by side; dragged onto "Pinned", or with the pin on its row,
 * it is kept atop the list; from the row menu it is archived into a folded
 * "Archived" list under its project, from where it comes back.
 */
export function ThreadTree() {
  const t = useT();
  // The day lines name their day in the UI language.
  const locale = useRunLocale();
  const projects = useIdeProjectsStore((state) => state.projects);
  const projectsLoaded = useIdeProjectsStore((state) => state.loaded);
  const activeWorkspaceId = useIdeProjectsStore((state) => state.activeWorkspaceId);
  // The coding view reads the projects only while it is on screen; until then the list reads them.
  useIdeProjectsFeed();
  // A thread row is "the one on screen" only while the main area shows threads.
  const onCoding = useEventStore((state) => IDE_SECTIONS.includes(state.activeSection));
  const layout = useIdeThreadsStore((state) => state.layout);
  const isGrid = layout === "grid";
  const onStage = !isGrid && onCoding;
  // Its button stands in the sidebar's head.
  const panel = useProjectChatSidebar();
  const gridProject = isGrid ? panel?.selection.projectId : undefined;
  const searchOpen = useThreadSearchStore((state) => state.open);
  const setSearchOpen = useThreadSearchStore((state) => state.setOpen);
  const pushToast = useEventStore((state) => state.pushToast);
  const sessions = useThreadChatStore((state) => state.sessions);
  const readAhead = useReadAhead();
  const catalog = useThreadChatStore((state) => state.catalog);
  const activeSessionId = useThreadChatStore((state) => state.activeSessionId);
  const selection = useIdeThreadsStore((state) => state.selection);
  const projectOf = useIdeThreadsStore((state) => state.projectOf);
  const seen = useIdeThreadsStore((state) => state.seen);
  // Whatever the list opens or starts shows in the main area, from any page.
  const act = useIdeThreadsStore.getState;
  const openThread = (sessionId: string, projectId: string) => { act().openThread(sessionId, projectId); showCodingThreads(); };
  const newThread = (projectId: string, target?: string) => {
    if (panel?.selection.projectId === projectId && target === undefined && envFilter === "all") {
      panel.pick(null);
      return;
    }
    const computerId = target ?? (envFilter === "local" ? "" : envFilter === "all" || paired ? undefined : envFilter);
    if (computerId !== undefined) {
      // Clear the old selection first. setDraft on a live thread would move it.
      const chat = useThreadChatStore.getState();
      chat.newChat();
      void useThreadChatStore.getState().setDraft({ computerId, cloudRepo: "", cloudBranch: "" });
    }
    act().newThread(projectId);
    showCodingThreads();
  };
  const openTeam = (teamId: string, projectId: string) => { act().openTeam(teamId, projectId); showCodingThreads(); };
  const newTeam = (projectId: string) => { act().newTeam(projectId); showCodingThreads(); };
  // Answered by the coding view itself, so it comes on screen first while keeping the active layout.
  const connectProject = () => {
    if (act().layout === "grid") showCodingGrid();
    else showCodingThreads();
    useIdeProjectsStore.getState().connectProject();
  };
  const teams = useTeamThreads().data;
  const filterStates = useSidebarFiltersStore((state) => state.states);
  const filterFlags = useSidebarFiltersStore((state) => state.flags);
  const threadFlags = useThreadFlagsStore((state) => state.flags);
  const activeFilter = useMemo(() => ({ states: filterStates, flags: filterFlags }), [filterStates, filterFlags]);
  const filterActive = hasActiveSidebarFilters(activeFilter);
  const filterNowMs = useMemo(() => Date.now(), [sessions, teams, filterStates, filterFlags, threadFlags, seen]);
  const forgetThread = useIdeThreadsStore((state) => state.forgetThread);
  const archived = useIdeThreadsStore((state) => state.archived);
  const pinned = useIdeThreadsStore((state) => state.pinned);
  const threadOrder = useIdeThreadsStore((state) => state.threadOrder);
  const threadOrderAt = useIdeThreadsStore((state) => state.threadOrderAt);
  const setThreadOrder = useIdeThreadsStore((state) => state.setThreadOrder);
  const restoreThread = useIdeThreadsStore((state) => state.restoreThread);
  const [expansion, setExpansion] = useState(readExpansion);
  const [filteredExpansion, setFilteredExpansion] = useState<Record<string, boolean>>({});
  const [foldStage, setFoldStage] = useState<Record<string, number>>({});
  // A thread row is over "Pinned": dropped there, it is pinned.
  const [pinDrop, setPinDrop] = useState(false);
  const [renaming, setRenaming] = useState<{ sessionId: string; title: string; list: RowList } | null>(null);
  const [menu, setMenu] = useState<{ sessionId: string; projectId: string; list: RowList } | null>(null);
  const [archiveOpen, setArchiveOpen] = useState<Record<string, boolean>>({});
  const [dragged, setDragged] = useState<{ sessionId: string; projectId: string } | null>(null);
  const [threadDrop, setThreadDrop] = useState<{ id: string; before: boolean } | null>(null);
  // A project folder being dragged to a new place, and where it would land.
  const [draggedProject, setDraggedProject] = useState<string | null>(null);
  const [projectDrop, setProjectDrop] = useState<{ id: string; before: boolean } | null>(null);
  const [reordering, setReordering] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  // Threads whose sub-agent rows the person folded away; open by default.
  const [subagentsFolded, setSubagentsFolded] = useState<Record<string, boolean>>({});
  const subagentsOwner = useThreadSubagentsStore((state) => state.sessionId);
  const subagentRows = useThreadSubagentsStore((state) => state.rows);
  const openSubagent = useThreadSubagentsStore((state) => openSubagentOf(state.open, selection.sessionId));
  // The draft and the team a row would mark as "here", only while the main area shows them.
  const staged = panel?.selection ?? (onStage ? selection : null);
  const menuAnchor = useRef<HTMLElement | null>(null);
  // A project's own menu: right-click on its row (at the pointer) or its ⋯ button (under it).
  const [projectMenu, setProjectMenu] = useState<{ projectId: string; point: { x: number; y: number } | null } | null>(null);
  const projectMenuAnchor = useRef<HTMLElement | null>(null);
  const [renamingProject, setRenamingProject] = useState<{ id: string; name: string } | null>(null);
  const [projectBusy, setProjectBusy] = useState<string | null>(null);
  const envFilter = useSidebarFiltersStore((state) => state.environment);
  const setEnvFilter = useSidebarFiltersStore((state) => state.setEnvironment);
  useEffect(() => { if (!filterActive) setFilteredExpansion({}); }, [filterActive]);
  const [paired, setPaired] = useState(false);
  useEffect(() => {
    if (!projectsLoaded) return;
    const url = new URL(window.location.href);
    const projectId = url.searchParams.get("pairedProject");
    if (!projectId) return;
    const threadId = url.searchParams.get("pairedThread");
    url.searchParams.delete("pairedProject");
    url.searchParams.delete("pairedThread");
    window.history.replaceState(window.history.state, "", url);
    if (projects.some((p) => p.id === projectId && !p.archived && !p.scratch)) {
      if (threadId) openThread(threadId, projectId);
      else newThread(projectId, "");
    } else {
      pushToast("error", t("ide_threads.environments.thread_failed"));
    }
  }, [projectsLoaded, projects]);

  useEffect(() => {
    const store = useThreadChatStore.getState();
    if (!store.catalog || store.catalogStale) void store.loadCatalog();
    void store.loadSessions();
  }, [onCoding]);

  const visible = useMemo(() => projects.filter((project) => !project.archived && !project.scratch), [projects]);
  // A team thread's members are read inside their team, not as threads of their own.
  const envSessions = useMemo(() => {
    const base = sessions.filter((session) => !session.team_id);
    if (envFilter === "all") return base;
    if (envFilter === "local") return base.filter((session) => !session.computer_id);
    return base.filter((session) => session.computer_id === envFilter);
  }, [sessions, envFilter]);
  const grouped = useMemo(
    () => threadsByProject(envSessions, visible, projectOf, threadOrder, threadOrderAt),
    [envSessions, visible, projectOf, threadOrder, threadOrderAt],
  );
  const teamsOf = useMemo(() => {
    const map = new Map<string, TeamThreadRow[]>();
    const visibleTeams: TeamThreadRow[] = [];
    for (const team of teams ?? []) {
      const projectId = projectIdFor({ session_id: team.team_id, cwd: team.cwd }, visible, projectOf);
      if (projectId) {
        visibleTeams.push(team);
        map.set(projectId, [...(map.get(projectId) ?? []), team]);
      }
    }
    return { map, visibleTeams };
  }, [teams, visible, projectOf]);
  const agentOf = useThreadMarks();
  const cloudOf = useMemo(() => {
    const map = new Map<string, CloudCapability>();
    for (const provider of catalog?.providers ?? []) {
      if (provider.cloud) map.set(provider.id, provider.cloud);
    }
    return map;
  }, [catalog]);
  const computers = useComputerChoices();
  const computerName = useMemo(() => new Map(computers.map((computer) => [computer.id, computer.name])), [computers]);
  const titleById = useMemo(() => {
    const map = new Map<string, string>();
    for (const row of sessions) map.set(row.session_id, threadTitle(row));
    return map;
  }, [sessions]);
  // With a terminal agent in front of it, no thread is the one on screen.
  const paneOpen = useIdeThreadsStore((state) => state.pane !== null);
  const openSessionId = panel ? panel.selection.sessionId : onStage && !paneOpen ? selection.sessionId ?? activeSessionId : null;
  // Which project each listed thread belongs to, for the list that crosses projects.
  const projectOfRow = useMemo(() => {
    const map = new Map<string, IdeProject>();
    for (const project of visible) for (const thread of grouped.get(project.id) ?? []) map.set(thread.session_id, project);
    return map;
  }, [grouped, visible]);
  const listed = useMemo(
    () => sessions.filter((session) => projectOfRow.has(session.session_id) && !(session.session_id in archived)),
    [sessions, projectOfRow, archived],
  );
  const matchesThread = (session: AgentChatSession) =>
    !filterActive || matchesSidebarFilter(session, activeFilter, threadFlags, seen, openSessionId, filterNowMs);
  const matchesTeam = (team: TeamThreadRow) =>
    !filterActive || matchesTeamSidebarFilter(team, activeFilter, filterNowMs);
  const totalFilterable = listed.length + teamsOf.visibleTeams.length;
  const matchedFilterable = useMemo(
    () => filterActive
      ? listed.filter((s) => matchesSidebarFilter(s, activeFilter, threadFlags, seen, openSessionId, filterNowMs)).length
        + teamsOf.visibleTeams.filter((tm) => matchesTeamSidebarFilter(tm, activeFilter, filterNowMs)).length
      : totalFilterable,
    [filterActive, listed, teamsOf.visibleTeams, activeFilter, threadFlags, seen, openSessionId, filterNowMs, totalFilterable],
  );
  // Keep the existing batched fallback for missed finish events while work is
  // visible in an unfocused window. Idle and hidden windows need no extra reads.
  const showProgress = useMemo(
    () => !isGrid && !paired && listed.some((row) => row.running),
    [isGrid, paired, listed],
  );
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (isWindowVisible() && (showProgress || !isWindowPaused())) void useThreadChatStore.getState().loadSessions();
    }, onCoding ? POLL_MS : IDLE_POLL_MS);
    return () => window.clearInterval(timer);
  }, [onCoding, showProgress]);
  const pinnedRows = useMemo(
    () => listed
      .filter((session) => session.session_id in pinned && (!gridProject || projectOfRow.get(session.session_id)?.id === gridProject) && (!filterActive || matchesSidebarFilter(session, activeFilter, threadFlags, seen, openSessionId, filterNowMs)))
      .sort((a, b) => (pinned[b.session_id] ?? 0) - (pinned[a.session_id] ?? 0)),
    [listed, pinned, gridProject, projectOfRow, filterActive, activeFilter, threadFlags, seen, openSessionId, filterNowMs],
  );

  const review = useSidebarReview();
  const reviewedId = !isGrid && !paired && review.focus?.thread && projectOfRow.has(review.focus.thread)
    ? review.focus.thread : null;
  const reviewedProject = reviewedId && !(reviewedId in pinned) && !review.folded
    ? projectOfRow.get(reviewedId)?.id : undefined;

  const setProjectOpen = (id: string, open: boolean) => {
    if (filterActive) setFilteredExpansion((current) => ({ ...current, [id]: open }));
    setExpansion((previous) => {
      const next = { ...previous, [id]: open };
      saveExpansion(next);
      return next;
    });
  };

  // A new thread moved to another folder (the composer's folder menu) shows
  // under it, also when that project was folded shut before.
  const draftProject = staged && staged.sessionId === null && (!staged.team || staged.team === TEAM_DRAFT) ? staged.projectId : "";
  useEffect(() => {
    if (draftProject) setExpansion((previous) => {
      if (previous[draftProject] !== false) return previous;
      const next = { ...previous, [draftProject]: true };
      saveExpansion(next);
      return next;
    });
  }, [draftProject]);

  const rename = async (session: AgentChatSession, title: string) => {
    const clean = title.trim();
    setRenaming(null);
    if (!clean || clean === threadTitle(session)) return;
    setBusy(session.session_id);
    try {
      await patchAgentChatSession(session.session_id, { title: clean });
      await useThreadChatStore.getState().loadSessions();
    } catch (error) {
      pushToast("error", error instanceof Error ? error.message : String(error));
    } finally {
      setBusy(null);
    }
  };

  const clearDrag = () => { setDragged(null); setThreadDrop(null); setDraggedThread(null); };
  const clearProjectDrag = () => { setDraggedProject(null); setProjectDrop(null); };

  const moveThread = (projectId: string, sourceId: string, targetId: string, before: boolean) => {
    const projectThreads = grouped.get(projectId) ?? [];
    const ids = projectThreads.map((thread) => thread.session_id);
    if (!orderAfterMove(ids.filter((id) => !(id in archived)), sourceId, targetId, before)) return;
    // Keep ranks for archived rows and older sessions outside the current list limit.
    const saved = threadOrder[projectId] ?? [];
    const visibleSet = new Set(ids);
    const next = orderAfterMove([...ids, ...saved.filter((id) => !visibleSet.has(id))], sourceId, targetId, before);
    const orderedAt = projectThreads.reduce((max, thread) => Math.max(max, threadOrderMs(thread)), Date.now());
    if (next) setThreadOrder(projectId, next, orderedAt);
  };

  /** Moves a folder before or after another one of its section: shown at once, then stored. */
  const moveProject = async (sourceId: string, targetId: string, before: boolean) => {
    if (reordering) return;
    const next = projectOrderAfterMove(visible, sourceId, targetId, before);
    if (!next) return;
    const { requestRefresh } = useIdeProjectsStore.getState();
    useIdeProjectsStore.setState((state) => ({ projects: sortByIds(state.projects, next) }));
    setReordering(true);
    try {
      await reorderProjects(next);
    } catch (error) {
      pushToast("error", reorderErrorMessage(error));
    } finally {
      setReordering(false);
      // The stored order comes back either way: the new one, or the old one after a failure.
      requestRefresh();
    }
  };

  const remove = async (sessionId: string) => {
    setBusy(sessionId);
    try {
      await useThreadChatStore.getState().removeSession(sessionId);
      forgetThread(sessionId);
      useThreadFlagsStore.getState().clearFlag(sessionId);
    } finally {
      setBusy(null);
    }
  };

  /** Renames or pins a project, then reads the list back. */
  const patchProjectRow = async (project: IdeProject, changes: { pinned?: boolean; name?: string }) => {
    if (projectBusy) return;
    setProjectBusy(project.id);
    try {
      try {
        await patchProject(project.id, changes);
      } catch (error) {
        if (!(error instanceof ChatLibraryError) || error.status !== 404) throw error;
        // A project known only from its workspaces has no library row yet:
        // register the folder once, then apply the same change.
        await openProject(project.path);
        await patchProject(project.id, changes);
      }
      // The workspace layout shows a one-workspace project as one row; its
      // workspace keeps the project's name so that row does not split.
      const solo = project.workspaces.length === 1 ? project.workspaces[0] : null;
      if (changes.name && solo?.status === "open" && solo.name.trim().toLowerCase() === project.name.trim().toLowerCase()) {
        await renameWorkspace(solo.id, changes.name);
      }
      useIdeProjectsStore.getState().requestRefresh();
    } catch (error) {
      pushToast("error", error instanceof Error ? error.message : String(error));
    } finally {
      setProjectBusy(null);
    }
  };

  const renameProject = (project: IdeProject, name: string) => {
    const clean = name.trim();
    setRenamingProject(null);
    if (clean && clean !== project.name) void patchProjectRow(project, { name: clean });
  };

  /**
   * Takes a project out of the sidebar. Its open workspaces close first (the
   * list derives a project from every workspace, so it would come straight
   * back); the folder and the threads' conversations stay where they are.
   */
  const removeProject = async (project: IdeProject): Promise<boolean> => {
    setProjectBusy(project.id);
    try {
      for (const workspace of project.workspaces) await removeWorkspace(workspace.id);
      await deleteProject(project.id);
      useIdeProjectsStore.getState().requestRefresh();
      return true;
    } catch (error) {
      pushToast("error", error instanceof Error ? error.message : String(error));
      return false;
    } finally {
      setProjectBusy(null);
    }
  };

  const projectActions: ProjectMenuActions = {
    newGroup: () => { /* groups opened from upstream ThreadTree */ },
    newThread: (project) => { setProjectOpen(project.id, true); newThread(project.id); },
    newTeam: (project) => { setProjectOpen(project.id, true); newTeam(project.id); },
    // Answered by the coding view's own dialog, in front of the terminal grid.
    newWorkspace: (project) => { showCodingGrid(); useIdeProjectsStore.getState().newWorkspace(project.id); },
    openIn: async (project, target, label) => {
      // A cold editor can take seconds to draw its first window: say at once that the click landed.
      pushToast("info", fill(t("ide_projects.opening"), { label }));
      try {
        if (!(await openProjectIn(project.id, target))) pushToast("error", fill(t("ide_projects.open_failed"), { label }));
      } catch (error) { pushToast("error", revealErrorMessage(error)); }
    },
    reveal: async (project) => {
      try { await revealProject(project.id); }
      catch (error) { pushToast("error", revealErrorMessage(error)); }
    },
    copyPath: async (project) => {
      const copied = await robustCopy(project.path);
      pushToast(copied ? "success" : "error", t(copied ? "ide_projects.path_copied" : "ide_projects.path_copy_failed"));
    },
    rename: (project) => setRenamingProject({ id: project.id, name: project.name }),
    togglePin: (project) => void patchProjectRow(project, { pinned: !project.pinned }),
    remove: removeProject,
  };

  /** A team thread's row in its project. */
  const teamRow = (team: TeamThreadRow, projectId: string, list: RowList) => {
    // A member's own thread, opened from the team, keeps its team marked.
    const selected = staged !== null && !paneOpen && (staged.team === team.team_id || staged.fromTeam === team.team_id);
    return <button key={team.team_id} type="button" aria-current={selected ? "page" : undefined}
      data-testid={`team-thread-${listTag(list)}row-${team.team_id}`}
      onClick={() => openTeam(team.team_id, projectId)} title={team.title}
      className={cn(
        ROW, "transition-colors hover:bg-muted hover:text-foreground", FOCUS_RING,
        selected ? "bg-muted text-foreground-strong" : "text-foreground-secondary",
      )}>
      <span className="flex h-4 w-4 shrink-0 items-center justify-center"><TeamThreadIcon className="h-3.5 w-3.5 text-muted-foreground" /></span>
      <span className="min-w-0 flex-1 truncate">{team.title}</span>
      {team.state === "running"
        ? <ThreadSpinner label={t("team_threads.state.running")} />
        : team.state === "needs_input"
          ? <StatusLabel tone="ask" text={t("team_threads.state.needs_input")} status="needs_input" />
          : team.state === "done"
            ? <Check aria-label={t("team_threads.state.done")} className="h-3.5 w-3.5 shrink-0 text-success" />
            : <span className="text-micro tabular-nums text-muted-foreground">{shortAge(team.updated_ms)}</span>}
    </button>;
  };

  /**
   * One thread's row, the same in every list. In its project it can be dragged
   * to a new place among the project's rows; `above` and `below` are its
   * neighbours there. `day` is the day line that leads it, if any.
   */
  const threadRow = (
    session: AgentChatSession, project: IdeProject, list: RowList,
    day: string | null = null, above?: AgentChatSession, below?: AgentChatSession,
  ) => {
    const selected = session.session_id === openSessionId && staged?.sessionId != null;
    const reviewing = reviewedId === session.session_id;
    const inProject = list === "project";
    const tag = listTag(list);
    const isPinned = session.session_id in pinned;
    const dayLine = day && <DayLine label={day} />;
    const status = threadRowState(session, seen, openSessionId);
    // A thread that needs the person keeps its label on screen while the row's actions show.
    const waiting = asksPerson(status);
    // A card the running turn holds: its pull requests are read as those of a thread at work.
    const held = status === "question" || status === "approval";
    const mark = agentOf.get(session.provider);
    const inCloud = isCloudTarget(session.computer_id);
    const cloud = inCloud ? cloudOf.get(session.provider) : undefined;
    const elsewhere = session.computer_id && !inCloud
      ? computerName.get(session.computer_id) || t("ide_panes.grid.another_computer") : undefined;
    const worktree = threadWorktree(session.cwd, project.path);
    const menuOpen = menu?.sessionId === session.session_id && menu.list === list;
    if (renaming?.sessionId === session.session_id && renaming.list === list) {
      return <Fragment key={session.session_id}>{dayLine}<form className="flex min-h-[30px] items-center gap-1 pl-[30px] pr-1"
        onSubmit={(event) => { event.preventDefault(); void rename(session, renaming.title); }}>
        <input autoFocus aria-label={fill(t("ide_projects.rename_named"), { target: threadTitle(session) })} value={renaming.title} maxLength={120}
          onChange={(event) => setRenaming({ sessionId: session.session_id, title: event.target.value, list })}
          onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); setRenaming(null); } }}
          onBlur={() => void rename(session, renaming.title)}
          className="min-w-0 flex-1 rounded border border-input bg-background px-2 py-1 text-sm text-foreground outline-none focus:ring-2 focus:ring-ring" />
        <button type="submit" aria-label={t("ide_threads.save_name")} className="rounded p-1 text-muted-foreground hover:text-foreground"><Check className="h-4 w-4" /></button>
        <button type="button" aria-label={t("ide_threads.cancel_renaming")} onMouseDown={(event) => event.preventDefault()} onClick={() => setRenaming(null)}
          className="rounded p-1 text-muted-foreground hover:text-foreground"><X className="h-4 w-4" /></button>
      </form></Fragment>;
    }
    // The open thread lists the sub-agents its coding agent spawned under it.
    const subRows = selected && subagentsOwner === session.session_id ? subagentRows : [];
    const subOpen = subRows.length > 0 && !subagentsFolded[session.session_id];
    const onSubagent = selected && openSubagent !== null && subRows.some((row) => row.id === openSubagent);
    // A thread takes a new place among its project's own rows only; the other lists keep their order.
    const canDrop = inProject && dragged?.projectId === project.id && dragged.sessionId !== session.session_id;
    const dropHere = threadDrop?.id === session.session_id ? threadDrop : null;
    return <Fragment key={session.session_id}>{dayLine}<div data-testid={`thread-${tag}row-${session.session_id}`}
      ref={reviewing ? review.reveal : undefined} data-review-current={reviewing ? review.focus?.id : undefined}
      draggable
      onDragStart={(event) => {
        readAhead.stop();
        event.dataTransfer.setData(THREAD_DRAG_MIME, session.session_id);
        event.dataTransfer.setData(THREAD_PROJECT_DRAG_MIME, project.id);
        event.dataTransfer.effectAllowed = "copyMove";
        setDraggedThread(session.session_id);
        setDragged({ sessionId: session.session_id, projectId: project.id });
      }}
      onDragEnd={clearDrag}
      onDragOver={(event) => {
        if (!canDrop || !event.dataTransfer.types.includes(THREAD_DRAG_MIME)) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = "move";
        const before = dropAbove(event);
        setThreadDrop((current) => current?.id === session.session_id && current.before === before
          ? current : { id: session.session_id, before });
      }}
      onDragLeave={(event) => {
        const next = event.relatedTarget;
        if (next instanceof Node && event.currentTarget.contains(next)) return;
        setThreadDrop((current) => current?.id === session.session_id ? null : current);
      }}
      onDrop={(event) => {
        if (!canDrop || event.dataTransfer.getData(THREAD_DRAG_MIME) !== dragged.sessionId
          || event.dataTransfer.getData(THREAD_PROJECT_DRAG_MIME) !== project.id) return;
        event.preventDefault();
        moveThread(project.id, dragged.sessionId, session.session_id, dropAbove(event));
        clearDrag();
      }}
      onPointerEnter={() => { if (!dragged) readAhead.start(session.session_id); }}
      onPointerLeave={readAhead.stop}
      className={cn(
        "group/thread relative flex min-h-[30px] items-center rounded-lg transition-colors hover:bg-muted",
        ((selected && !onSubagent) || menuOpen) && "bg-muted",
        reviewing && REVIEW_ROW,
        dragged?.sessionId === session.session_id && "opacity-40",
        dropHere?.before && "before:pointer-events-none before:absolute before:inset-x-2 before:-top-0.5 before:z-10 before:h-0.5 before:rounded-full before:bg-primary",
        dropHere?.before === false && "after:pointer-events-none after:absolute after:inset-x-2 after:-bottom-0.5 after:z-10 after:h-0.5 after:rounded-full after:bg-primary",
      )}
      onContextMenu={(event) => {
        event.preventDefault();
        // Keep the app-wide edit menu (EditContextMenu) from opening on top.
        event.stopPropagation();
        menuAnchor.current = event.currentTarget;
        setMenu({ sessionId: session.session_id, projectId: project.id, list });
      }}>
      {subRows.length > 0 && <SubagentFoldToggle open={subOpen} count={subRows.length} title={threadTitle(session)}
        onToggle={() => setSubagentsFolded((current) => ({ ...current, [session.session_id]: subOpen }))} />}
      <button type="button" aria-current={reviewing ? "true" : selected ? (onSubagent ? "true" : "page") : undefined}
        aria-keyshortcuts={inProject ? "Alt+ArrowUp Alt+ArrowDown" : undefined}
        onClick={() => {
          // The thread's own row leads back from a sub-agent to the main conversation.
          useThreadSubagentsStore.getState().openAgent(session.session_id, null);
          if (panel?.selection.projectId === project.id) panel.pick(session.session_id); else openThread(session.session_id, project.id);
        }}
        onKeyDown={(event) => {
          if (!inProject || !event.altKey || (event.key !== "ArrowUp" && event.key !== "ArrowDown")) return;
          event.preventDefault();
          const before = event.key === "ArrowUp";
          const target = before ? above : below;
          if (target) moveThread(project.id, session.session_id, target.session_id, before);
        }}
        onDoubleClick={() => setRenaming({ sessionId: session.session_id, title: threadTitle(session), list })}
        className={cn(
          ROW, "flex-1 cursor-grab active:cursor-grabbing", FOCUS_RING,
          selected || reviewing ? "text-foreground-strong" : "text-foreground-secondary group-hover/thread:text-foreground",
        )}>
        {/* The coding agent's own logo leads the row, where a plain list keeps a bullet;
            a thread Dodaios opened carries its mark on the logo's lower right. */}
        <span className="relative flex h-4 w-4 shrink-0 items-center justify-center">
          {mark
            ? <AgentMark agent={mark.agent} label={mark.label} variant="plain" size="sm" />
            : <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-muted-foreground/60" />}
          {session.started_by && <StartedByBadge startedBy={session.started_by} testId={`thread-${tag}started-by-${session.session_id}`} />}
          {session.forked_from && <ForkedBadge sourceTitle={titleById.get(session.forked_from)} secondary={Boolean(session.started_by)} testId={`thread-${tag}forked-${session.session_id}`} />}
        </span>
        {/* The full name shows over the name only: on the whole row it came
            up over the pull request card as well. */}
        <ThreadTitleText session={session} className="min-w-0 flex-1" />
        {/* Marks on the right, one column each: its flag, its pull requests, where it works (worktree, cloud), what it is doing. */}
        <ThreadFlagMark sessionId={session.session_id} />
        <ThreadPullRequests
          sessionId={session.session_id}
          running={Boolean(session.running)}
          waiting={held}
          updatedMs={session.updated_ms}
        />
        {/* Requests for input stay visible alongside row actions, including on touchscreens. */}
        {worktree && <span role="img" aria-label={fill(t("ide_threads.in_worktree"), { worktree })}
          title={fill(t("ide_threads.in_worktree"), { worktree })}
          data-testid={`thread-${tag}worktree-${session.session_id}`}
          className="flex shrink-0 items-center">
          <GitBranch aria-hidden className="h-3.5 w-3.5 text-muted-foreground" strokeWidth={1.75} />
        </span>}
        {/* What the thread is doing, in a word. The slot keeps a mark's width when it is empty, so the other marks stay in their columns. */}
        <span className={cn("flex min-w-[14px] shrink-0 items-center justify-center", !waiting && (menuOpen ? "hidden" : ROW_HOVER_HIDDEN))}>
          {!waiting && busy === session.session_id
            ? <ThreadSpinner />
            : <StatusMark status={status} />}
        </span>
      </button>
      {/* A thread that does not run on this computer says so at the far right:
          in its provider's cloud (a click opens the session in that cloud's web
          app) or on another connected computer. It stands outside the row's
          button, so the click opens the cloud page and not the thread. */}
      {inCloud && <CloudMark testId={`thread-${tag}cloud-${session.session_id}`}
        href={cloudSessionUrl(cloud, session.vendor_session) || undefined} cloudLabel={cloud?.label} />}
      {elsewhere && <CloudMark testId={`thread-${tag}cloud-${session.session_id}`} computer={elsewhere} />}
      <div data-testid={`thread-${tag}actions-${session.session_id}`} className={cn(
        "flex shrink-0 items-center overflow-hidden",
        menuOpen ? "w-auto pr-1" : ROW_HOVER_SHOWN,
      )}>
        {/* One click keeps the thread under "Pinned" atop the list, or lets it go again. */}
        <button type="button" data-testid={`thread-${tag}pin-${session.session_id}`}
          aria-label={`${t(isPinned ? "sidebar.unpin_chat" : "sidebar.pin_chat")}: ${threadTitle(session)}`}
          title={t(isPinned ? "sidebar.unpin_chat" : "sidebar.pin_chat")}
          onClick={() => act().setPinned(session.session_id, !isPinned)}
          className="rounded p-1 text-muted-foreground hover:bg-background/70 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
          {isPinned ? <PinOff className="h-3.5 w-3.5" /> : <Pin className="h-3.5 w-3.5" />}
        </button>
        <button type="button" aria-label={fill(t("ide_threads.thread_actions_for"), { target: threadTitle(session) })} aria-haspopup="menu" aria-expanded={menuOpen}
          onClick={(event) => {
            menuAnchor.current = event.currentTarget;
            setMenu(menuOpen ? null : { sessionId: session.session_id, projectId: project.id, list });
          }}
          className="rounded p-1 text-muted-foreground hover:bg-background/70 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
          <MoreHorizontal className="h-3.5 w-3.5" />
        </button>
      </div>
    </div>
    {subOpen && <ThreadTreeSubagents rows={subRows} openId={onSubagent ? openSubagent : null} threadTitle={threadTitle(session)}
      onOpen={(id) => useThreadSubagentsStore.getState().openAgent(session.session_id, id)} />}
    </Fragment>;
  };

  const projectRow = (project: IdeProject) => {
    const all = grouped.get(project.id) ?? [];
    const threads = all.filter((thread) => !(thread.session_id in archived) && matchesThread(thread));
    const manualOrder = Boolean(threadOrder[project.id]?.length && (threadOrderAt[project.id] ?? 0) > 0);
    const stored = all.filter((thread) => thread.session_id in archived)
      .sort((a, b) => (archived[b.session_id] ?? 0) - (archived[a.session_id] ?? 0));
    const reviewingHere = project.id === reviewedProject;
    const archiveShown = Boolean(archiveOpen[project.id] || (reviewingHere && reviewedId && reviewedId in archived));
    const teamRows = (teamsOf.map.get(project.id) ?? []).filter(matchesTeam);
    const draftHere = staged !== null && staged.sessionId === null && !staged.team && staged.projectId === project.id;
    const teamDraftHere = staged?.team === TEAM_DRAFT && staged.projectId === project.id;
    // A pinned chat stands under Pinned instead, so no chat is listed (or lit) twice.
    const inFolder = threads.filter((thread) => !(thread.session_id in pinned));
    if (filterActive && inFolder.length === 0 && teamRows.length === 0 && !draftHere && !teamDraftHere) return null;
    const open = filterActive ? (filteredExpansion[project.id] ?? true) : reviewingHere || (expansion[project.id] ?? (threads.length > 0 || teamRows.length > 0 || draftHere || teamDraftHere));
    const stateOf = (thread: AgentChatSession) => threadRowState(thread, seen, openSessionId);
    const asks = (thread: AgentChatSession) => asksPerson(stateOf(thread));
    const stage = foldStage[project.id] ?? 0;
    const foldLimit = filterActive || stage >= FOLD_STAGES.length ? inFolder.length : FOLD_STAGES[stage];
    // Keep requests visible even beyond the fold limit, without polling every older thread.
    const shown = inFolder.filter((thread, index) =>
      index < foldLimit || (reviewingHere && thread.session_id === reviewedId) || asks(thread));
    const hidden = inFolder.length - shown.length;
    const running = threads.filter((thread) => thread.running && !asks(thread)).length;
    // A folder shut by hand says what the most pressing of its threads needs.
    const asked = open ? undefined : THREAD_ASKS.find((state) => inFolder.some((thread) => stateOf(thread) === state));
    const dropBefore = projectDrop?.id === project.id && projectDrop.before;
    const dropAfter = projectDrop?.id === project.id && !projectDrop.before;
    const menuOpenHere = projectMenu?.projectId === project.id;
    const renamingHere = renamingProject?.id === project.id;
    return <div key={project.id} className="mb-px" data-testid={`thread-project-${project.id}`}>
      <div draggable={!reordering && !renamingHere} data-testid={`thread-project-header-${project.id}`}
        onContextMenu={(event) => {
          event.preventDefault();
          // Keep the app-wide edit menu (EditContextMenu) from opening on top.
          event.stopPropagation();
          if (renamingHere) return;
          projectMenuAnchor.current = event.currentTarget;
          setProjectMenu({ projectId: project.id, point: { x: event.clientX, y: event.clientY } });
        }}
        // The menu's editor rows are read while the pointer is on the way to it.
        onPointerEnter={() => { if (!cachedLaunchers(project.id)) void loadLaunchers(project.id); }}
        onDragStart={(event) => {
          if (reordering) { event.preventDefault(); return; }
          event.dataTransfer.setData(PROJECT_DRAG_MIME, project.id);
          event.dataTransfer.effectAllowed = "move";
          setDraggedProject(project.id);
        }}
        onDragEnd={clearProjectDrag}
        onDragOver={(event) => {
          // Only a folder moves here; a thread row carries its own payload and is left alone.
          if (!draggedProject || draggedProject === project.id || !event.dataTransfer.types.includes(PROJECT_DRAG_MIME)) return;
          event.preventDefault();
          event.dataTransfer.dropEffect = "move";
          const before = dropAbove(event);
          setProjectDrop((current) => current?.id === project.id && current.before === before ? current : { id: project.id, before });
        }}
        onDragLeave={(event) => {
          const next = event.relatedTarget as Node | null;
          if (next && event.currentTarget.contains(next)) return;
          setProjectDrop((current) => current?.id === project.id ? null : current);
        }}
        onDrop={(event) => {
          if (!draggedProject) return;
          event.preventDefault();
          const sourceId = event.dataTransfer.getData(PROJECT_DRAG_MIME) || draggedProject;
          const before = dropAbove(event);
          clearProjectDrag();
          void moveProject(sourceId, project.id, before);
        }}
        className={cn("group relative flex min-h-[30px] items-center rounded-lg pr-1 transition-colors hover:bg-muted",
          menuOpenHere && "bg-muted",
          draggedProject === project.id && "opacity-40",
          dropBefore && "before:absolute before:-top-0.5 before:left-2 before:right-2 before:h-0.5 before:rounded-full before:bg-primary",
          dropAfter && "after:absolute after:-bottom-0.5 after:left-2 after:right-2 after:h-0.5 after:rounded-full after:bg-primary")}>
        {renamingHere ? <form className="flex min-h-[30px] min-w-0 flex-1 items-center gap-1 pl-[30px]"
          onSubmit={(event) => { event.preventDefault(); renameProject(project, renamingProject.name); }}>
          <input autoFocus aria-label={fill(t("ide_projects.rename_named"), { target: project.name })} value={renamingProject.name} maxLength={80}
            data-testid={`thread-project-rename-${project.id}`}
            onFocus={(event) => event.currentTarget.select()}
            onChange={(event) => setRenamingProject({ id: project.id, name: event.target.value })}
            onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); setRenamingProject(null); } }}
            onBlur={() => renameProject(project, renamingProject.name)}
            className="min-w-0 flex-1 rounded border border-input bg-background px-2 py-1 text-sm text-foreground outline-none focus:ring-2 focus:ring-ring" />
          <button type="submit" aria-label={fill(t("ide_projects.save_named"), { target: project.name })} className="rounded p-1 text-muted-foreground hover:text-foreground"><Check className="h-4 w-4" /></button>
          <button type="button" aria-label={t("ide_threads.cancel_renaming")} onMouseDown={(event) => event.preventDefault()} onClick={() => setRenamingProject(null)}
            className="rounded p-1 text-muted-foreground hover:text-foreground"><X className="h-4 w-4" /></button>
        </form> : <>
        <button type="button" aria-expanded={open} aria-label={fill(t(open ? "ide_projects.collapse_named" : "ide_projects.expand_named"), { target: project.name })}
          onClick={() => { if (filterActive) setFilteredExpansion((current) => ({ ...current, [project.id]: !open })); else { if (reviewingHere && open) review.hide(); setProjectOpen(project.id, !open); } }}
          onKeyDown={(event) => {
            // Alt with an arrow moves the folder one place, for those who do not drag.
            if (!event.altKey || (event.key !== "ArrowUp" && event.key !== "ArrowDown")) return;
            event.preventDefault();
            const neighbour = projectNeighbour(visible, project.id, event.key === "ArrowUp");
            if (neighbour) void moveProject(project.id, neighbour.id, event.key === "ArrowUp");
          }}
          title={fill(t("ide_projects.drag_hint"), { target: project.path })}
          className={cn(ROW, "flex-1 text-foreground-secondary group-hover:text-foreground", FOCUS_RING)}>
          {open
            ? <FolderOpen aria-hidden className="h-4 w-4 shrink-0 text-muted-foreground" strokeWidth={1.75} />
            : <Folder aria-hidden className="h-4 w-4 shrink-0 text-muted-foreground" strokeWidth={1.75} />}
          <span className="min-w-0 flex-1 truncate">{project.name}</span>
          {asked && <>
            <StatusMark status={asked} className={FOLDER_LABEL} />
            <StatusDot status={asked} className={FOLDER_DOT} />
          </>}
          {projectBusy === project.id
            ? <ThreadSpinner />
            : !open && running > 0 && <ThreadSpinner label={fill(t("ide_threads.count_working"), { count: running })} />}
        </button>
        {/* Folded to no width until the row is hovered or focused, so the name has the row to itself. */}
        <div className={cn("flex shrink-0 items-center overflow-hidden", menuOpenHere ? "w-auto" : PROJECT_ACTIONS_SHOWN)}>
        <button type="button" aria-label={fill(t("ide_threads.new_thread_in"), { project: project.name })} title={t("ide_threads.new_thread")}
          data-testid={`thread-new-${project.id}`}
          onClick={() => { setProjectOpen(project.id, true); newThread(project.id); }}
          className={HOVER_ACTION}>
          <SquarePen className="h-3.5 w-3.5" strokeWidth={1.75} />
        </button>
        <button type="button" aria-label={fill(t("team_threads.new_in"), { project: project.name })} title={t("team_threads.new")}
          data-testid={`team-thread-new-${project.id}`}
          onClick={() => { setProjectOpen(project.id, true); newTeam(project.id); }}
          className={HOVER_ACTION}>
          <TeamThreadIcon className="h-3.5 w-3.5" />
        </button>
        <button type="button" aria-label={fill(t("ide_projects.project_actions_for"), { target: project.name })} title={t("ide_projects.project_actions")}
          aria-haspopup="menu" aria-expanded={menuOpenHere} data-testid={`thread-project-more-${project.id}`}
          onClick={(event) => {
            projectMenuAnchor.current = event.currentTarget;
            setProjectMenu(menuOpenHere ? null : { projectId: project.id, point: null });
          }}
          className={cn(HOVER_ACTION, menuOpenHere && "opacity-100")}>
          <MoreHorizontal className="h-3.5 w-3.5" />
        </button>
        </div>
        </>}
      </div>
      {/* The chats' names stand flush under their folder's; a gap says where the folder ends. */}
      {open && <div data-testid={`thread-project-rows-${project.id}`} className="mb-2 flex flex-col gap-px">
        {teamDraftHere && <div aria-current="page" className={cn(ROW, "bg-muted text-muted-foreground")}>
          <span className="flex h-4 w-4 shrink-0 items-center justify-center"><TeamThreadIcon className="h-3.5 w-3.5" /></span>
          <span className="min-w-0 flex-1 truncate">{t("team_threads.new")}</span>
        </div>}
        {teamRows.map((team) => teamRow(team, project.id, "project"))}
        {draftHere && <div aria-current="page" className={cn(ROW, "bg-muted text-muted-foreground")}>
          <span className="flex h-4 w-4 shrink-0 items-center justify-center"><SquarePen aria-hidden className="h-3.5 w-3.5" strokeWidth={1.75} /></span>
          <span className="min-w-0 flex-1 truncate">{t("ide_threads.new_thread")}</span>
        </div>}
        {shown.map((session, index) => threadRow(session, project, "project",
          manualOrder ? null : threadDayBreak(threadOrderMs(session), index > 0 ? threadOrderMs(shown[index - 1]) : null, locale),
          shown[index - 1], shown[index + 1]))}
        {!filterActive && inFolder.length > FOLD_STAGES[0] && (hidden > 0 || stage > 0) && <button type="button"
          onClick={() => setFoldStage((current) => ({ ...current, [project.id]: hidden > 0 ? Math.min((current[project.id] ?? 0) + 1, FOLD_STAGES.length) : 0 }))}
          className={cn("flex min-h-[30px] items-center rounded-md text-left text-sm text-muted-foreground hover:text-foreground", TITLE_INSET, FOCUS_RING)}>
          {hidden > 0 ? fill(t("ide_threads.show_more"), { count: hidden }) : t("ide_threads.show_less")}
        </button>}
        {!filterActive && threads.length === 0 && !draftHere && !teamDraftHere && <button type="button" onClick={() => newThread(project.id)}
          className={cn("flex min-h-[30px] items-center gap-2 rounded-md text-left text-sm text-muted-foreground hover:text-foreground", TITLE_INSET, FOCUS_RING)}>
          <Plus aria-hidden className="h-3.5 w-3.5" />{t("ide_threads.start_thread")}
        </button>}
        {stored.length > 0 && <button type="button" aria-expanded={archiveShown}
          data-testid={`thread-archived-${project.id}`}
          onClick={() => {
            if (reviewingHere && archiveShown && reviewedId && reviewedId in archived) review.hide();
            setArchiveOpen((current) => ({ ...current, [project.id]: !archiveShown }));
          }}
          className={cn("flex min-h-[30px] items-center gap-1 rounded-md pl-[30px] text-left text-sm text-muted-foreground hover:text-foreground", FOCUS_RING)}>
          {archiveShown ? <ChevronDown aria-hidden className="h-3.5 w-3.5" /> : <ChevronRight aria-hidden className="h-3.5 w-3.5" />}
          {fill(t("ide_threads.archived_count"), { count: stored.length })}
        </button>}
        {archiveShown && stored.map((session) => {
          const selected = session.session_id === openSessionId && staged?.sessionId != null;
          const reviewing = reviewedId === session.session_id;
          const menuOpen = menu?.sessionId === session.session_id && menu.list === "project";
          return <div key={session.session_id} data-testid={`thread-archived-row-${session.session_id}`}
            ref={reviewing ? review.reveal : undefined} data-review-current={reviewing ? review.focus?.id : undefined}
            className={cn("group/thread relative flex min-h-[30px] items-center rounded-lg transition-colors hover:bg-muted", (selected || menuOpen) && "bg-muted", reviewing && REVIEW_ROW)}
            onContextMenu={(event) => {
              event.preventDefault();
              event.stopPropagation();
              menuAnchor.current = event.currentTarget;
              setMenu({ sessionId: session.session_id, projectId: project.id, list: "project" });
            }}>
            <button type="button" aria-current={reviewing ? "true" : selected ? "page" : undefined}
              onClick={() => { if (panel?.selection.projectId === project.id) { panel.pick(session.session_id); } else { openThread(session.session_id, project.id); } }} title={threadTitle(session)}
              className={cn(ROW, "flex-1 text-muted-foreground", TITLE_INSET, FOCUS_RING)}>
              <span className="min-w-0 flex-1 truncate">{threadTitle(session)}</span>
              <ThreadFlagMark sessionId={session.session_id} />
              {busy === session.session_id
                ? <ThreadSpinner />
                : <span className="shrink-0 text-micro tabular-nums transition-opacity group-hover/thread:opacity-0 [@media(hover:none)]:opacity-0">{shortAge(session.updated_ms)}</span>}
            </button>
            <div className={cn(
              "absolute inset-y-0 right-0 flex items-center rounded-r-md bg-gradient-to-l from-muted from-60% to-transparent pl-5 pr-1 transition-opacity",
              menuOpen ? "opacity-100" : "pointer-events-none opacity-0 group-hover/thread:pointer-events-auto group-hover/thread:opacity-100 group-focus-within/thread:pointer-events-auto group-focus-within/thread:opacity-100 [@media(hover:none)]:pointer-events-auto [@media(hover:none)]:opacity-100",
            )}>
              <button type="button" aria-label={fill(t("ide_threads.restore_named"), { target: threadTitle(session) })} title={t("ide_threads.restore")}
                onClick={() => restoreThread(session.session_id)}
                className="rounded p-1 text-muted-foreground hover:bg-background/70 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                <ArchiveRestore className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>;
        })}
      </div>}
    </div>;
  };

  const menuSession = menu ? sessions.find((session) => session.session_id === menu.sessionId) ?? null : null;
  const menuThreads = menu ? (grouped.get(menu.projectId) ?? []).filter((thread) => !(thread.session_id in archived) && !(thread.session_id in pinned)) : [];
  // Pinned projects lead the folders.
  const folders = useMemo(
    () => [...visible.filter((project) => project.pinned), ...visible.filter((project) => !project.pinned)],
    [visible],
  );

  return <div data-testid="ide-thread-tree" className="flex-1 select-none pb-3 pl-2">
    <ThreadSearch open={searchOpen} onClose={() => setSearchOpen(false)} projects={visible}
      onOpened={(projectId) => setProjectOpen(projectId, true)} />
    {!isGrid && <EnvironmentStrip selected={envFilter} onSelect={setEnvFilter} onPairedChange={setPaired}
      onRemoteThreadCreated={(draft) => newThread(draft.project_id, draft.env_id)} />}
    {review.focus && !reviewedId && <ReviewLocation focus={review.focus} reveal={review.reveal}/>}
    {/* Both Chat threads and Grid workspaces stay mounted so switching between
        Chat and Grid is instantaneous with zero layout jump or lazy flash. */}
    <div data-testid="sidebar-chat-list" hidden={(isGrid && !panel) || paired} className={cn("sidebar-chat-list", ((isGrid && !panel) || paired) && "hidden")}>
    <SidebarActiveFilterBar matchedCount={matchedFilterable} totalCount={totalFilterable} />
    {filterActive && matchedFilterable === 0 && (projectsLoaded || visible.length > 0) && <SidebarFilteredEmpty />}
    {/* Pinned stands first, and only while something is pinned; a thread row dropped on it joins it. */}
    {pinnedRows.length > 0 && <div data-testid="thread-tree-pinned" data-drop-active={pinDrop || undefined}
      onDragOver={(event) => {
        if (!event.dataTransfer.types.includes(THREAD_DRAG_MIME)) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = "copy";
        setPinDrop(true);
      }}
      onDragLeave={(event) => {
        const next = event.relatedTarget;
        if (next instanceof Node && event.currentTarget.contains(next)) return;
        setPinDrop(false);
      }}
      onDrop={(event) => {
        const sessionId = event.dataTransfer.getData(THREAD_DRAG_MIME);
        setPinDrop(false);
        if (!sessionId) return;
        event.preventDefault();
        act().setPinned(sessionId, true);
        clearDrag();
      }}
      className={cn("rounded-lg transition-colors", pinDrop && "bg-primary/10")}>
      <SectionLabel label={t("sidebar.pinned")} />
      <div className="flex flex-col gap-px">
        {pinnedRows.map((session) => threadRow(session, projectOfRow.get(session.session_id)!, "pinned"))}
      </div>
    </div>}
    <div>
      <SectionLabel label={t("ide_threads.projects")}>
        <button type="button" aria-label={t("ide_projects.connect_title")} title={t("ide_projects.connect_folder_title")} onClick={connectProject}
          className={cn("flex h-6 w-6 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground", FOCUS_RING)}>
          <FolderPlus aria-hidden className="h-3.5 w-3.5" strokeWidth={1.75} />
        </button>
      </SectionLabel>
      <div data-testid="thread-tree-projects" data-tour="nav-agentic-ide">
        {folders.map(projectRow)}
        {/* Not read yet is not "none": a window that just started says it is loading. */}
        {visible.length === 0 && (!projectsLoaded || !filterActive) && <p role={projectsLoaded ? undefined : "status"} className="px-2 py-2 text-sm text-muted-foreground">
          {t(projectsLoaded ? "ide_projects.empty" : "common.loading")}
        </p>}
      </div>
    </div>
    </div>

    <div data-testid="sidebar-grid-list" hidden={!isGrid} className={cn(!isGrid && "hidden")}>
      <SectionLabel label={t("ide_threads.projects")}>
        {activeWorkspaceId && <button type="button" data-testid="sidebar-grid-options"
          aria-label={t("sidebar.workspace_options")} title={t("sidebar.workspace_options")}
          onClick={() => { showCodingGrid(); useIdeProjectsStore.getState().openWorkspaceOptions(activeWorkspaceId); }}
          className={cn("flex h-6 w-6 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground", FOCUS_RING)}>
          <MoreHorizontal aria-hidden className="h-3.5 w-3.5" />
        </button>}
        <button type="button" aria-label={t("ide_projects.connect_title")} title={t("ide_projects.connect_folder_title")} onClick={connectProject}
          className={cn("flex h-6 w-6 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground", FOCUS_RING)}>
          <FolderPlus aria-hidden className="h-3.5 w-3.5" strokeWidth={1.75} />
        </button>
      </SectionLabel>
      <IdeProjectTree onStage={onCoding && isGrid} />
    </div>

    <ProjectMenu anchor={projectMenuAnchor} point={projectMenu?.point ?? null}
      project={projectMenu ? visible.find((project) => project.id === projectMenu.projectId) ?? null : null}
      threads={projectMenu ? (grouped.get(projectMenu.projectId) ?? []).filter((thread) => !(thread.session_id in archived)) : []}
      busy={projectBusy !== null} actions={projectActions} onClose={() => setProjectMenu(null)} />

    <ThreadRowMenu anchor={menuAnchor} projectId={menu?.projectId ?? ""} session={menu ? menuSession : null} siblings={menuThreads}
      onClose={() => setMenu(null)}
      onRename={(session) => setRenaming({ sessionId: session.session_id, title: threadTitle(session), list: menu?.list ?? "project" })}
      onMove={moveThread} onNewThread={newThread} onRemove={(sessionId) => void remove(sessionId)} />
  </div>;
}
