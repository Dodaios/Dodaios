import { Fragment, useEffect, useMemo, useRef, useState, type DragEvent, type ReactNode } from "react";
import { Archive, ArchiveRestore, ArrowDown, ArrowUp, Check, ChevronDown, ChevronRight, Columns2, Folder, FolderOpen, FolderPlus, GitBranch, Hash, History, Loader2, MessageCircleQuestion, MoreHorizontal, Pencil, Plus, ShieldQuestion, SquarePen, SquarePlus, Trash2, X } from "lucide-react";
import { AgentMark } from "@/components/agentic/AgentMark";
import { patchAgentChatSession, type AgentChatSession } from "@/lib/agentChatApi";
import { removeWorkspace, renameWorkspace, type IdeProject } from "@/lib/agenticIdeApi";
import { cn } from "@/lib/utils";
import { fill, useT } from "@/i18n";
import { useRunLocale } from "@/components/runs/format";
import { useEventStore } from "@/store/events";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { ChatLibraryError, deleteProject, openProject, openProjectIn, patchProject, reorderProjects, revealProject } from "@/lib/chatLibraryApi";
import { robustCopy } from "@/lib/clipboard";
import { PROJECT_DRAG_MIME, orderAfterMove, projectNeighbour, projectOrderAfterMove, reorderErrorMessage, sortByIds } from "../projectOrder";
import { cachedLaunchers, loadLaunchers, revealErrorMessage } from "../projectLaunchers";
import { MAX_THREAD_COLUMNS, TEAM_DRAFT, useIdeThreadsStore } from "@/store/ideThreads";
import { useTeamThreads, type TeamThreadRow } from "@/lib/teamThreadsApi";
import { openSubagentOf, useThreadSubagentsStore } from "@/store/threadSubagents";
import { ThreadMenuItem, ThreadMenuSeparator, ThreadPopover } from "./ThreadPopover";
import { ProjectMenu, type ProjectMenuActions } from "./ProjectMenu";
import { SubagentFoldToggle, ThreadTreeSubagents } from "./ThreadTreeSubagents";
import { ThreadPullRequests } from "./ThreadPullRequests";
import { ThreadFlagMark, ThreadFlagMenuItems, ThreadFlagNamesEditor } from "./ThreadFlags";
import { useThreadFlagsStore } from "@/store/threadFlags";
import { ThreadSearch } from "./ThreadSearch";
import { StartedByBadge } from "./StartedByBadge";
import { copyThreadCode, shownThreadCode } from "./threadCode";
import { LiveVoiceIcon, NewThreadIcon, SearchThreadsIcon, TeamThreadIcon } from "./ThreadStartIcons";
import { THREAD_DRAG_MIME, THREAD_PROJECT_DRAG_MIME, projectIdFor, setDraggedThread, shortAge, threadDayBreak, threadOrderMs, threadStatus, threadTitle, threadWorktree, threadsByProject, useThreadChatStore, type ThreadStatus } from "./threadModel";

const EXPANSION_KEY = "jarvis.ide.threadExpansion.v1";
/** Threads a project shows before "Show more": enough to fill a tall sidebar. */
const FOLDED_COUNT = 20;
/** How often the list asks for fresh session rows while it is on screen. */
const POLL_MS = 4000;
const FOCUS_RING = "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";
/** One row of the list: the same height, inset and type for actions, projects and threads. */
const ROW = "flex min-h-8 min-w-0 items-center gap-2.5 rounded-md px-2 text-left text-base";
/** Where a thread's title starts: the row inset, the leading mark and the gap after it. */
const TITLE_INSET = "pl-[34px]";
/** A small action that only shows while its row is hovered or focused. */
const HOVER_ACTION = cn(
  "flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-[opacity,color,background-color] hover:bg-background/70 hover:text-foreground",
  "opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 [@media(hover:none)]:opacity-100",
  FOCUS_RING,
);
/**
 * A start row at the top of the list, drawn like the app's main navigation:
 * a bright label after an 18px mark of its own (ThreadStartIcons), no frame.
 * The mark sits a step quieter than the label and brightens with the row.
 * Inset, icon and gap still add up to TITLE_INSET, so the labels line up
 * with the projects' names.
 */
const ACTION_ROW = cn(
  "group/action flex min-h-8 w-full min-w-0 items-center gap-2 rounded-lg px-2 text-left text-base text-foreground transition-colors hover:bg-secondary",
  FOCUS_RING,
);
const ACTION_ICON = "h-[18px] w-[18px] shrink-0 text-foreground-secondary transition-colors group-hover/action:text-foreground";
/**
 * A thread row's actions sit in the row, folded to no width until the row is
 * hovered or focused; they never cover the row's pull request mark.
 */
const ROW_HOVER_SHOWN = cn(
  "w-0 opacity-0 group-hover/thread:w-auto group-hover/thread:pr-1 group-hover/thread:opacity-100",
  "group-focus-within/thread:w-auto group-focus-within/thread:pr-1 group-focus-within/thread:opacity-100",
  "[@media(hover:none)]:w-auto [@media(hover:none)]:pr-1 [@media(hover:none)]:opacity-100",
);
/** The status mark gives its place to the actions. */
const ROW_HOVER_HIDDEN = "group-hover/thread:hidden group-focus-within/thread:hidden [@media(hover:none)]:hidden";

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
 * The mark at a row's end: what the thread is doing. A thread whose agent
 * needs the person (a question, an approval) shows the same icon as the card
 * waiting in its chat, in the warning colour, so it stands out in the list.
 */
function StatusMark({ status }: { status: ThreadStatus }) {
  const t = useT();
  if (status === "question" || status === "approval") {
    const Icon = status === "question" ? MessageCircleQuestion : ShieldQuestion;
    const label = t(status === "question" ? "ide_threads.waiting_answer" : "ide_threads.waiting_approval");
    return <span role="img" aria-label={label} title={label} data-status={status} className="flex shrink-0 items-center">
      <Icon aria-hidden className="h-3.5 w-3.5 text-warning" strokeWidth={2} />
    </span>;
  }
  if (status === "running") {
    return <Loader2 role="img" aria-label={t("ide_threads.sub_status_running")} className="h-3.5 w-3.5 shrink-0 animate-spin text-muted-foreground" />;
  }
  if (status === "unseen") {
    return <span role="img" aria-label={t("ide_threads.new_activity")} title={t("ide_threads.new_activity")} className="h-2 w-2 shrink-0 rounded-full bg-accent" />;
  }
  return null;
}

/** A quiet heading over a group of rows, with its own small actions on the right. */
function SectionLabel({ label, children }: { label: string; children?: ReactNode }) {
  return <div className="flex min-h-8 items-end justify-between gap-2 pb-1 pl-2 pr-1 pt-4 text-sm text-muted-foreground">
    <span className="truncate">{label}</span>
    {children && <div className="flex items-center gap-0.5">{children}</div>}
  </div>;
}

/**
 * Where a project's threads cross into an earlier day: the day's name at the
 * titles' inset and a hairline to the row's end. Quieter than a section label,
 * so the list still reads as one.
 */
function DayLine({ label }: { label: string }) {
  return <div role="separator" aria-label={label} data-testid="thread-day-line"
    className={cn("flex h-6 select-none items-center gap-2 pr-2 pt-1", TITLE_INSET)}>
    <span className="shrink-0 text-micro text-muted-foreground/70">{label}</span>
    <span aria-hidden className="h-px min-w-0 flex-1 bg-border/70" />
  </div>;
}

function dropAbove(event: DragEvent<HTMLElement>): boolean {
  const rect = event.currentTarget.getBoundingClientRect();
  return event.clientY - rect.top < rect.height / 2;
}

/**
 * The sidebar while the IDE shows threads: every project with its threads,
 * newest activity first, each named by the title its coding CLI gave the
 * conversation and marked with that CLI's logo. A project row opens and
 * folds; its "+" starts a new thread in it. A thread dragged onto the thread
 * view opens side by side; from the row menu it is archived into a folded
 * "Archived" list under its project, from where it comes back.
 */
export function ThreadTree() {
  const t = useT();
  // The day lines name their day in the UI language.
  const locale = useRunLocale();
  const projects = useIdeProjectsStore((state) => state.projects);
  const connectProject = useIdeProjectsStore((state) => state.connectProject);
  const toggleVoice = useIdeProjectsStore((state) => state.toggleVoice);
  // In this layout search is a row of the list and searches the threads themselves.
  const [searchOpen, setSearchOpen] = useState(false);
  const pushToast = useEventStore((state) => state.pushToast);
  const sessions = useThreadChatStore((state) => state.sessions);
  const readAhead = useReadAhead();
  const catalog = useThreadChatStore((state) => state.catalog);
  const activeSessionId = useThreadChatStore((state) => state.activeSessionId);
  const selection = useIdeThreadsStore((state) => state.selection);
  const projectOf = useIdeThreadsStore((state) => state.projectOf);
  const seen = useIdeThreadsStore((state) => state.seen);
  const openThread = useIdeThreadsStore((state) => state.openThread);
  const newThread = useIdeThreadsStore((state) => state.newThread);
  const openTeam = useIdeThreadsStore((state) => state.openTeam);
  const newTeam = useIdeThreadsStore((state) => state.newTeam);
  const teams = useTeamThreads().data;
  const forgetThread = useIdeThreadsStore((state) => state.forgetThread);
  const archived = useIdeThreadsStore((state) => state.archived);
  const threadOrder = useIdeThreadsStore((state) => state.threadOrder);
  const setThreadOrder = useIdeThreadsStore((state) => state.setThreadOrder);
  const archiveThread = useIdeThreadsStore((state) => state.archiveThread);
  const restoreThread = useIdeThreadsStore((state) => state.restoreThread);
  const split = useIdeThreadsStore((state) => state.split);
  const placeColumn = useIdeThreadsStore((state) => state.placeColumn);
  const [expansion, setExpansion] = useState(readExpansion);
  const [showAll, setShowAll] = useState<Record<string, boolean>>({});
  const [renaming, setRenaming] = useState<{ sessionId: string; title: string } | null>(null);
  const [menu, setMenu] = useState<{ sessionId: string; projectId: string } | null>(null);
  const [archiveOpen, setArchiveOpen] = useState<Record<string, boolean>>({});
  const [dragged, setDragged] = useState<{ sessionId: string; projectId: string } | null>(null);
  const [threadDrop, setThreadDrop] = useState<{ id: string; before: boolean } | null>(null);
  // A project folder being dragged to a new place, and where it would land.
  const [draggedProject, setDraggedProject] = useState<string | null>(null);
  const [projectDrop, setProjectDrop] = useState<{ id: string; before: boolean } | null>(null);
  const [reordering, setReordering] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  // The row menu shows the flag names to edit in place of its rows.
  const [editingFlags, setEditingFlags] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  // Threads whose sub-agent rows the person folded away; open by default.
  const [subagentsFolded, setSubagentsFolded] = useState<Record<string, boolean>>({});
  const subagentsOwner = useThreadSubagentsStore((state) => state.sessionId);
  const subagentRows = useThreadSubagentsStore((state) => state.rows);
  const openSubagent = useThreadSubagentsStore((state) => openSubagentOf(state.open, selection.sessionId));
  const menuAnchor = useRef<HTMLElement | null>(null);
  // A project's own menu: right-click on its row (at the pointer) or its ⋯ button (under it).
  const [projectMenu, setProjectMenu] = useState<{ projectId: string; point: { x: number; y: number } | null } | null>(null);
  const projectMenuAnchor = useRef<HTMLElement | null>(null);
  const [renamingProject, setRenamingProject] = useState<{ id: string; name: string } | null>(null);
  const [projectBusy, setProjectBusy] = useState<string | null>(null);

  useEffect(() => {
    const store = useThreadChatStore.getState();
    if (!store.catalog || store.catalogStale) void store.loadCatalog();
    void store.loadSessions();
    const timer = window.setInterval(() => { void useThreadChatStore.getState().loadSessions(); }, POLL_MS);
    return () => window.clearInterval(timer);
  }, []);

  const visible = useMemo(() => projects.filter((project) => !project.archived && !project.scratch), [projects]);
  // A team thread's members are read inside their team, not as threads of their own.
  const grouped = useMemo(
    () => threadsByProject(sessions.filter((session) => !session.team_id), visible, projectOf, threadOrder),
    [sessions, visible, projectOf, threadOrder],
  );
  const teamsOf = useMemo(() => {
    const map = new Map<string, TeamThreadRow[]>();
    for (const team of teams ?? []) {
      const projectId = projectIdFor({ session_id: team.team_id, cwd: team.cwd }, visible, projectOf);
      if (projectId) map.set(projectId, [...(map.get(projectId) ?? []), team]);
    }
    return map;
  }, [teams, visible, projectOf]);
  const agentOf = useMemo(() => {
    const map = new Map<string, { agent: string; label: string }>();
    for (const provider of catalog?.providers ?? []) {
      if (provider.agent) map.set(provider.id, { agent: provider.agent, label: provider.label });
    }
    return map;
  }, [catalog]);
  // With a terminal agent in front of it, no thread is the one on screen.
  const paneOpen = useIdeThreadsStore((state) => state.pane !== null);
  const openSessionId = paneOpen ? null : selection.sessionId ?? activeSessionId;

  const setProjectOpen = (id: string, open: boolean) => setExpansion((previous) => {
    const next = { ...previous, [id]: open };
    saveExpansion(next);
    return next;
  });

  // A new thread moved to another folder (the composer's folder menu) shows
  // under it, also when that project was folded shut before.
  const draftProject = selection.sessionId === null && !selection.team ? selection.projectId : "";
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
    const ids = (grouped.get(projectId) ?? []).map((thread) => thread.session_id);
    if (!orderAfterMove(ids.filter((id) => !(id in archived)), sourceId, targetId, before)) return;
    // Keep ranks for archived rows and older sessions outside the current list limit.
    const saved = threadOrder[projectId] ?? [];
    const ranked = new Set(saved);
    const next = orderAfterMove([...ids.filter((id) => !ranked.has(id)), ...saved], sourceId, targetId, before);
    if (next) setThreadOrder(projectId, next);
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
    setConfirmDelete(null);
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
    newThread: (project) => { setProjectOpen(project.id, true); newThread(project.id); },
    newTeam: (project) => { setProjectOpen(project.id, true); newTeam(project.id); },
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

  /** A new thread or team goes into the project in view, else the first one; with none, a folder is connected first. */
  const startIn = (start: (projectId: string) => void) => {
    const current = visible.find((project) => project.id === selection.projectId);
    const target = current ?? visible.find((project) => project.pinned) ?? visible[0];
    if (!target) { connectProject(); return; }
    setProjectOpen(target.id, true);
    start(target.id);
  };

  const projectRow = (project: IdeProject) => {
    const all = grouped.get(project.id) ?? [];
    const threads = all.filter((thread) => !(thread.session_id in archived));
    const manualOrder = Boolean(threadOrder[project.id]);
    const stored = all.filter((thread) => thread.session_id in archived)
      .sort((a, b) => (archived[b.session_id] ?? 0) - (archived[a.session_id] ?? 0));
    const archiveShown = archiveOpen[project.id] ?? false;
    const teamRows = teamsOf.get(project.id) ?? [];
    const draftHere = selection.sessionId === null && !selection.team && selection.projectId === project.id;
    const teamDraftHere = selection.team === TEAM_DRAFT && selection.projectId === project.id;
    const open = expansion[project.id] ?? (threads.length > 0 || teamRows.length > 0 || draftHere || teamDraftHere);
    const shown = showAll[project.id] ? threads : threads.slice(0, FOLDED_COUNT);
    const running = threads.filter((thread) => thread.running).length;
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
        className={cn("group relative flex min-h-8 items-center rounded-md pr-1 transition-colors hover:bg-muted",
          menuOpenHere && "bg-muted",
          draggedProject === project.id && "opacity-40",
          dropBefore && "before:absolute before:-top-0.5 before:left-2 before:right-2 before:h-0.5 before:rounded-full before:bg-primary",
          dropAfter && "after:absolute after:-bottom-0.5 after:left-2 after:right-2 after:h-0.5 after:rounded-full after:bg-primary")}>
        {renamingHere ? <form className="flex min-h-8 min-w-0 flex-1 items-center gap-1 pl-[30px]"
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
          onClick={() => setProjectOpen(project.id, !open)}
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
          {projectBusy === project.id
            ? <Loader2 aria-hidden className="h-3.5 w-3.5 shrink-0 animate-spin text-muted-foreground" />
            : !open && running > 0 && <Loader2 aria-label={fill(t("ide_threads.count_working"), { count: running })} className="h-3.5 w-3.5 shrink-0 animate-spin text-muted-foreground" />}
        </button>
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
        </>}
      </div>
      {open && <div className="mb-2 flex flex-col gap-px">
        {teamDraftHere && <div aria-current="page" className={cn(ROW, "bg-muted text-muted-foreground")}>
          <span className="flex h-4 w-4 shrink-0 items-center justify-center"><TeamThreadIcon className="h-3.5 w-3.5" /></span>
          <span className="min-w-0 flex-1 truncate">{t("team_threads.new")}</span>
        </div>}
        {teamRows.map((team) => {
          // A member's own thread, opened from the team, keeps its team marked.
          const selected = !paneOpen && (selection.team === team.team_id || selection.fromTeam === team.team_id);
          return <button key={team.team_id} type="button" aria-current={selected ? "page" : undefined}
            data-testid={`team-thread-row-${team.team_id}`}
            onClick={() => openTeam(team.team_id, project.id)} title={team.title}
            className={cn(
              ROW, "py-1 transition-colors hover:bg-muted hover:text-foreground", FOCUS_RING,
              selected ? "bg-muted text-foreground-strong" : "text-foreground-secondary",
            )}>
            <span className="flex h-4 w-4 shrink-0 items-center justify-center"><TeamThreadIcon className="h-3.5 w-3.5 text-muted-foreground" /></span>
            <span className="min-w-0 flex-1 truncate">{team.title}</span>
            {team.state === "running"
              ? <Loader2 aria-label={t("team_threads.state.running")} className="h-3.5 w-3.5 shrink-0 animate-spin text-muted-foreground" />
              : team.state === "needs_input"
                ? <span aria-label={t("team_threads.state.needs_input")} className="h-2 w-2 shrink-0 rounded-full bg-warning" />
                : team.state === "done"
                  ? <Check aria-label={t("team_threads.state.done")} className="h-3.5 w-3.5 shrink-0 text-success" />
                  : <span className="text-micro tabular-nums text-muted-foreground">{shortAge(team.updated_ms)}</span>}
          </button>;
        })}
        {draftHere && <div aria-current="page" className={cn(ROW, "bg-muted text-muted-foreground")}>
          <span className="flex h-4 w-4 shrink-0 items-center justify-center"><SquarePen aria-hidden className="h-3.5 w-3.5" strokeWidth={1.75} /></span>
          <span className="min-w-0 flex-1 truncate">{t("ide_threads.new_thread")}</span>
        </div>}
        {shown.map((session, index) => {
          const selected = session.session_id === openSessionId && selection.sessionId !== null;
          const day = manualOrder ? null : threadDayBreak(threadOrderMs(session), index > 0 ? threadOrderMs(shown[index - 1]) : null, locale);
          const dayLine = day && <DayLine label={day} />;
          const status = threadStatus(session, seen, openSessionId);
          const mark = agentOf.get(session.provider);
          const worktree = threadWorktree(session.cwd, project.path);
          const menuOpen = menu?.sessionId === session.session_id;
          if (renaming?.sessionId === session.session_id) {
            return <Fragment key={session.session_id}>{dayLine}<form className="flex min-h-8 items-center gap-1 pl-[30px] pr-1"
              onSubmit={(event) => { event.preventDefault(); void rename(session, renaming.title); }}>
              <input autoFocus aria-label={fill(t("ide_projects.rename_named"), { target: threadTitle(session) })} value={renaming.title} maxLength={120}
                onChange={(event) => setRenaming({ sessionId: session.session_id, title: event.target.value })}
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
          const canDrop = dragged?.projectId === project.id && dragged.sessionId !== session.session_id;
          const dropHere = threadDrop?.id === session.session_id ? threadDrop : null;
          return <Fragment key={session.session_id}>{dayLine}<div data-testid={`thread-row-${session.session_id}`}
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
              "group/thread relative flex min-h-8 items-center rounded-md transition-colors hover:bg-muted",
              ((selected && !onSubagent) || menuOpen) && "bg-muted",
              dragged?.sessionId === session.session_id && "opacity-40",
              dropHere?.before && "before:pointer-events-none before:absolute before:inset-x-2 before:-top-0.5 before:z-10 before:h-0.5 before:rounded-full before:bg-primary",
              dropHere?.before === false && "after:pointer-events-none after:absolute after:inset-x-2 after:-bottom-0.5 after:z-10 after:h-0.5 after:rounded-full after:bg-primary",
            )}
            onContextMenu={(event) => {
              event.preventDefault();
              // Keep the app-wide edit menu (EditContextMenu) from opening on top.
              event.stopPropagation();
              menuAnchor.current = event.currentTarget;
              setMenu({ sessionId: session.session_id, projectId: project.id });
            }}>
            {subRows.length > 0 && <SubagentFoldToggle open={subOpen} count={subRows.length} title={threadTitle(session)}
              onToggle={() => setSubagentsFolded((current) => ({ ...current, [session.session_id]: subOpen }))} />}
            <button type="button" aria-current={selected ? (onSubagent ? "true" : "page") : undefined}
              aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown"
              onClick={() => {
                // The thread's own row leads back from a sub-agent to the main conversation.
                useThreadSubagentsStore.getState().openAgent(session.session_id, null);
                openThread(session.session_id, project.id);
              }}
              onKeyDown={(event) => {
                if (!event.altKey || (event.key !== "ArrowUp" && event.key !== "ArrowDown")) return;
                event.preventDefault();
                const before = event.key === "ArrowUp";
                const target = shown[index + (before ? -1 : 1)];
                if (target) moveThread(project.id, session.session_id, target.session_id, before);
              }}
              onDoubleClick={() => setRenaming({ sessionId: session.session_id, title: threadTitle(session) })}
              className={cn(
                ROW, "flex-1 cursor-grab py-1 active:cursor-grabbing", FOCUS_RING,
                selected ? "text-foreground-strong" : "text-foreground-secondary group-hover/thread:text-foreground",
              )}>
              {/* The coding agent's own logo leads the row, where a plain list keeps a bullet;
                  a thread Dodaios opened carries its mark on the logo's lower right. */}
              <span className="relative flex h-4 w-4 shrink-0 items-center justify-center">
                {mark
                  ? <AgentMark agent={mark.agent} label={mark.label} variant="plain" size="sm" />
                  : <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-muted-foreground/60" />}
                {session.started_by && <StartedByBadge startedBy={session.started_by} testId={`thread-started-by-${session.session_id}`} />}
              </span>
              {/* The full name shows over the name only: on the whole row it came
                  up over the pull request card as well. */}
              <span title={threadTitle(session)} className="min-w-0 flex-1 truncate">{threadTitle(session)}</span>
              {/* Marks on the right, one column each: its flag, its pull requests, where it works, what it is doing. */}
              <ThreadFlagMark sessionId={session.session_id} />
              <ThreadPullRequests sessionId={session.session_id} />
              {/* The pull request and worktree marks stay in sight on hover; only
                  the status mark gives its place to the actions. */}
              {worktree && <span role="img" aria-label={fill(t("ide_threads.in_worktree"), { name: worktree })}
                title={fill(t("ide_threads.in_worktree"), { name: worktree })}
                data-testid={`thread-worktree-${session.session_id}`}
                className="flex shrink-0 items-center">
                <GitBranch aria-hidden className="h-3.5 w-3.5 text-muted-foreground" strokeWidth={1.75} />
              </span>}
              <span className={cn("flex w-3.5 shrink-0 items-center justify-center", menuOpen ? "hidden" : ROW_HOVER_HIDDEN)}>
                {busy === session.session_id
                  ? <Loader2 aria-hidden className="h-3.5 w-3.5 shrink-0 animate-spin text-muted-foreground" />
                  : <StatusMark status={status} />}
              </span>
            </button>
            <div data-testid={`thread-actions-${session.session_id}`} className={cn(
              "flex shrink-0 items-center overflow-hidden",
              menuOpen ? "w-auto pr-1" : ROW_HOVER_SHOWN,
            )}>
              <button type="button" aria-label={fill(t("ide_threads.thread_actions_for"), { target: threadTitle(session) })} aria-haspopup="menu" aria-expanded={menuOpen}
                onClick={(event) => {
                  menuAnchor.current = event.currentTarget;
                  setMenu(menuOpen ? null : { sessionId: session.session_id, projectId: project.id });
                }}
                className="rounded p-1 text-muted-foreground hover:bg-background/70 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                <MoreHorizontal className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
          {subOpen && <ThreadTreeSubagents rows={subRows} openId={onSubagent ? openSubagent : null} threadTitle={threadTitle(session)}
            onOpen={(id) => useThreadSubagentsStore.getState().openAgent(session.session_id, id)} />}
          </Fragment>;
        })}
        {threads.length > FOLDED_COUNT && <button type="button"
          onClick={() => setShowAll((current) => ({ ...current, [project.id]: !current[project.id] }))}
          className={cn("flex min-h-7 items-center rounded-md text-left text-sm text-muted-foreground hover:text-foreground", TITLE_INSET, FOCUS_RING)}>
          {showAll[project.id] ? t("ide_threads.show_less") : fill(t("ide_threads.show_more"), { count: threads.length - FOLDED_COUNT })}
        </button>}
        {threads.length === 0 && !draftHere && !teamDraftHere && <button type="button" onClick={() => newThread(project.id)}
          className={cn("flex min-h-7 items-center gap-2 rounded-md text-left text-sm text-muted-foreground hover:text-foreground", TITLE_INSET, FOCUS_RING)}>
          <Plus aria-hidden className="h-3.5 w-3.5" />{t("ide_threads.start_thread")}
        </button>}
        {stored.length > 0 && <button type="button" aria-expanded={archiveShown}
          data-testid={`thread-archived-${project.id}`}
          onClick={() => setArchiveOpen((current) => ({ ...current, [project.id]: !archiveShown }))}
          className={cn("flex min-h-7 items-center gap-1 rounded-md pl-[30px] text-left text-sm text-muted-foreground hover:text-foreground", FOCUS_RING)}>
          {archiveShown ? <ChevronDown aria-hidden className="h-3.5 w-3.5" /> : <ChevronRight aria-hidden className="h-3.5 w-3.5" />}
          {fill(t("ide_threads.archived_count"), { count: stored.length })}
        </button>}
        {archiveShown && stored.map((session) => {
          const selected = session.session_id === openSessionId && selection.sessionId !== null;
          const menuOpen = menu?.sessionId === session.session_id;
          return <div key={session.session_id} data-testid={`thread-archived-row-${session.session_id}`}
            className={cn("group/thread relative flex min-h-8 items-center rounded-md transition-colors hover:bg-muted", (selected || menuOpen) && "bg-muted")}
            onContextMenu={(event) => {
              event.preventDefault();
              event.stopPropagation();
              menuAnchor.current = event.currentTarget;
              setMenu({ sessionId: session.session_id, projectId: project.id });
            }}>
            <button type="button" aria-current={selected ? "page" : undefined}
              onClick={() => openThread(session.session_id, project.id)} title={threadTitle(session)}
              className={cn(ROW, "flex-1 py-1 text-muted-foreground", TITLE_INSET, FOCUS_RING)}>
              <span className="min-w-0 flex-1 truncate">{threadTitle(session)}</span>
              <ThreadFlagMark sessionId={session.session_id} />
              {busy === session.session_id
                ? <Loader2 aria-hidden className="h-3.5 w-3.5 shrink-0 animate-spin text-muted-foreground" />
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
  const menuArchived = menuSession !== null && menuSession.session_id in archived;
  const menuThreads = menu ? (grouped.get(menu.projectId) ?? []).filter((thread) => !(thread.session_id in archived)) : [];
  const menuIndex = menuThreads.findIndex((thread) => thread.session_id === menu?.sessionId);
  const menuAbove = menuThreads[menuIndex - 1];
  const menuBelow = menuIndex >= 0 ? menuThreads[menuIndex + 1] : undefined;
  // A thread that is working or waiting for an answer stays in view: archived, nobody would see it ask.
  const menuBusy = Boolean(menuSession?.running) || Boolean(menuSession?.pending_approvals?.length);
  // "Open side by side": not for the thread the main column shows, nor when every column is taken.
  const menuInMain = menuSession !== null && selection.sessionId === menuSession.session_id;
  const menuInSide = menuSession !== null && split.some((thread) => thread.sessionId === menuSession.session_id);
  const columnsFull = split.length + 1 >= MAX_THREAD_COLUMNS;

  return <div data-testid="ide-thread-tree" className="flex-1 select-none px-2 pb-3 pt-2">
    {/* What one starts from here, as rows: a thread, a search, a team, a voice call. */}
    <div role="group" aria-label={t("ide_threads.layout_threads")} className="flex flex-col gap-px">
      <button type="button" data-testid="thread-tree-new-thread" onClick={() => startIn(newThread)} className={ACTION_ROW}>
        <NewThreadIcon className={ACTION_ICON} />
        <span className="min-w-0 flex-1 truncate">{t("ide_threads.new_thread")}</span>
      </button>
      <button type="button" data-testid="thread-tree-search" aria-haspopup="dialog" onClick={() => setSearchOpen(true)} className={ACTION_ROW}>
        <SearchThreadsIcon className={ACTION_ICON} />
        <span className="min-w-0 flex-1 truncate">{t("quick_switch.sidebar_search")}</span>
      </button>
      <button type="button" data-testid="thread-tree-new-team" onClick={() => startIn(newTeam)} className={ACTION_ROW}>
        <TeamThreadIcon className={ACTION_ICON} />
        <span className="min-w-0 flex-1 truncate">{t("team_threads.new")}</span>
      </button>
      <button type="button" data-testid="thread-tree-voice" onClick={toggleVoice} className={ACTION_ROW}>
        <LiveVoiceIcon className={ACTION_ICON} />
        <span className="min-w-0 flex-1 truncate">Dodaios Live</span>
      </button>
    </div>
    <ThreadSearch open={searchOpen} onClose={() => setSearchOpen(false)} projects={visible}
      onOpened={(projectId) => setProjectOpen(projectId, true)} />
    {visible.some((project) => project.pinned) && <>
      <SectionLabel label={t("ide_projects.pinned")} />
      {visible.filter((project) => project.pinned).map(projectRow)}
    </>}
    <SectionLabel label={t("ide_threads.projects")}>
      <button type="button" aria-label={t("ide_projects.connect_title")} title={t("ide_projects.connect_folder_title")} onClick={connectProject}
        className={cn("flex h-6 w-6 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground", FOCUS_RING)}>
        <FolderPlus aria-hidden className="h-3.5 w-3.5" strokeWidth={1.75} />
      </button>
    </SectionLabel>
    {visible.filter((project) => !project.pinned).map(projectRow)}
    {visible.length === 0 && <p className="px-2 py-2 text-sm text-muted-foreground">{t("ide_projects.empty")}</p>}

    <ProjectMenu anchor={projectMenuAnchor} point={projectMenu?.point ?? null}
      project={projectMenu ? visible.find((project) => project.id === projectMenu.projectId) ?? null : null}
      threads={projectMenu ? (grouped.get(projectMenu.projectId) ?? []).filter((thread) => !(thread.session_id in archived)) : []}
      busy={projectBusy !== null} actions={projectActions} onClose={() => setProjectMenu(null)} />

    <ThreadPopover anchor={menuAnchor} open={menu !== null && menuSession !== null} onClose={() => { setMenu(null); setConfirmDelete(null); setEditingFlags(false); }}
      label={t("ide_threads.thread_actions")} width={250}>
      {menu && menuSession && (editingFlags
        ? <ThreadFlagNamesEditor onClose={() => setEditingFlags(false)} />
        : confirmDelete === menu.sessionId
        ? <div className="p-2">
          <p className="text-sm text-foreground">{t("ide_threads.delete_confirm")}</p>
          <p className="mt-1 text-xs text-muted-foreground">{t("ide_threads.delete_body")}</p>
          <div className="mt-3 flex justify-end gap-2">
            <button type="button" onClick={() => setConfirmDelete(null)} className="rounded-md px-2.5 py-1 text-sm text-muted-foreground hover:bg-secondary">{t("common.cancel")}</button>
            <button type="button" onClick={() => { const id = menu.sessionId; setMenu(null); void remove(id); }}
              className="rounded-md bg-destructive px-2.5 py-1 text-sm text-destructive-foreground">{t("common.delete")}</button>
          </div>
        </div>
        : <div role="menu">
          <ThreadMenuItem icon={<Pencil className="h-3.5 w-3.5" />} label={t("ide_threads.rename")}
            onSelect={() => { setRenaming({ sessionId: menuSession.session_id, title: threadTitle(menuSession) }); setMenu(null); }} />
          <ThreadMenuItem icon={<Columns2 className="h-3.5 w-3.5" />} label={t("ide_threads.open_side_by_side")}
            disabled={menuInMain || menuInSide || columnsFull}
            onSelect={() => { placeColumn({ sessionId: menuSession.session_id, projectId: menu.projectId }, split.length + 1); setMenu(null); }} />
          {!menuArchived && <>
            <ThreadMenuItem icon={<ArrowUp className="h-3.5 w-3.5" />} label={t("ide_threads.move_up")} disabled={!menuAbove}
              onSelect={() => {
                if (menuAbove) moveThread(menu.projectId, menu.sessionId, menuAbove.session_id, true);
                setMenu(null);
              }} />
            <ThreadMenuItem icon={<ArrowDown className="h-3.5 w-3.5" />} label={t("ide_threads.move_down")} disabled={!menuBelow}
              onSelect={() => {
                if (menuBelow) moveThread(menu.projectId, menu.sessionId, menuBelow.session_id, false);
                setMenu(null);
              }} />
            {threadOrder[menu.projectId] && <ThreadMenuItem icon={<History className="h-3.5 w-3.5" />} label={t("ide_threads.sort_by_activity")}
              onSelect={() => { setThreadOrder(menu.projectId, null); setMenu(null); }} />}
          </>}
          <ThreadMenuItem icon={<SquarePlus className="h-3.5 w-3.5" />} label={t("ide_threads.new_thread_here")}
            onSelect={() => { newThread(menu.projectId); setMenu(null); }} />
          {shownThreadCode(menuSession) && <ThreadMenuItem icon={<Hash className="h-3.5 w-3.5" />} label={t("ide_threads.code.copy")}
            hint={<span className="font-mono">{shownThreadCode(menuSession)}</span>}
            onSelect={() => { void copyThreadCode(shownThreadCode(menuSession)); setMenu(null); }} />}
          {menuArchived
            ? <ThreadMenuItem icon={<ArchiveRestore className="h-3.5 w-3.5" />} label={t("ide_threads.restore")}
              onSelect={() => { restoreThread(menuSession.session_id); setMenu(null); }} />
            : <ThreadMenuItem icon={<Archive className="h-3.5 w-3.5" />} label={t("ide_threads.archive")} disabled={menuBusy}
              onSelect={() => { archiveThread(menuSession.session_id); setMenu(null); }} />}
          <ThreadMenuSeparator />
          <ThreadFlagMenuItems sessionId={menuSession.session_id} onDone={() => setMenu(null)} onEditNames={() => setEditingFlags(true)} />
          <ThreadMenuSeparator />
          <ThreadMenuItem icon={<Trash2 className="h-3.5 w-3.5" />} label={t("common.delete")} danger disabled={Boolean(menuSession.running)}
            onSelect={() => setConfirmDelete(menu.sessionId)} />
        </div>)}
    </ThreadPopover>
  </div>;
}
