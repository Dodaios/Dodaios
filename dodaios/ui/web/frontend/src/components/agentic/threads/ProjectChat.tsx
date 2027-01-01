import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { MessageSquare, PanelLeft, Plus, X } from "lucide-react";
import { PaneResizer } from "@/components/layout/PaneResizer";
import { BrandedSelect } from "@/components/ui/select";
import { useElementSize } from "@/hooks/useElementSize";
import { useResizablePane } from "@/hooks/useResizablePane";
import { fill, useT } from "@/i18n";
import type { IdeProject } from "@/lib/agenticIdeApi";
import { cn } from "@/lib/utils";
import { createAgentChatStore } from "@/store/agentChat";
import type { IdeWorkspace } from "@/store/ideChat";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useProjectChatHost, useProjectChatSidebar } from "@/store/threadActionsHost";
import { useThreadGroupsStore } from "@/store/threadGroups";
import { projectsWithGroups } from "./threadGroupModel";
import { comparablePath, projectIdFor, ThreadChatContext, threadsByProject, threadTitle, useThreadChatStore } from "./threadModel";
import { ThreadView } from "./ThreadView";

const PANEL = "ide-project-chat";
const MIN_WIDTH = 340;
const ACTION = "inline-flex size-7 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

/** Match the actual editor/grid directory, including a thread's checkout outside its project. */
export function projectAt(workspace: IdeWorkspace | null, projects: IdeProject[], threadProject: string) {
  if (!workspace?.path) return null;
  const path = comparablePath(workspace.path);
  // A grid workspace registered under a parent can point at a separately connected child.
  const id = projects.find((p) => comparablePath(p.path) === path)?.id || threadProject
    || projectIdFor({ session_id: "", cwd: workspace.path }, projects, {})
    || projects.find((p) => p.workspaces.some((w) => w.id === workspace.id))?.id;
  const owner = projects.find((p) => p.id === id);
  return owner && !owner.archived && !owner.scratch ? owner : null;
}

/** The panel sits outside the right panel's frame, so even a maximized tab can share the row. */
export function ProjectChatFrame({ workspace, mainVisible, onScreen, children }: {
  workspace: IdeWorkspace | null; mainVisible: boolean; onScreen: boolean; children: ReactNode;
}) {
  const t = useT();
  const host = useProjectChatHost();
  const frame = useRef<HTMLElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const [parked, setParked] = useState<string | null>(null);
  const projects = useIdeProjectsStore((s) => s.projects);
  const selection = useIdeThreadsStore((s) => s.selection);
  const threads = useIdeThreadsStore((s) => s.layout === "threads" && !s.pane);
  const split = useIdeThreadsStore((s) => s.split);
  const activeFolder = useThreadChatStore((s) => s.activeSession?.session_id === selection.sessionId ? s.activeSession.cwd : "");
  const sameThread = threads && activeFolder && comparablePath(activeFolder) === comparablePath(workspace?.path ?? "");
  const owner = useIdeThreadsStore((s) => selection.projectId || s.projectOf[selection.sessionId ?? ""] || "");
  const project = useMemo(() => projectAt(workspace, projects, sameThread ? owner : ""),
    [workspace, projects, sameThread, owner]);
  const scope = JSON.stringify([project?.id, workspace?.path]);
  const visible = mainVisible && (threads || split.length > 0) && Boolean(project || activeFolder);
  const shown = open && Boolean(project);
  const label = !project ? t("ide_threads.connect_folder_first") : shown ? t("ide_threads.hide_chat_panel")
    : visible ? t("ide_threads.show_another_chat") : t("ide_threads.show_chat_panel");
  const close = () => { setParked(scope); setOpen(false); toggle.current?.focus(); };
  const { width } = useElementSize(frame);
  const beside = useIdeSidePanelStore((s) => s.open && !s.maximized);
  // On a narrow desktop the panel floats over the workspace instead of crushing the editor.
  const room = width - (beside ? 600 : 320);
  const overlay = room < MIN_WIDTH;
  const max = overlay ? width || 4096 : room;
  const pane = useResizablePane({ storageKey: "jarvis.agenticIde.projectChatWidth.v1", defaultSize: 440, min: MIN_WIDTH, max });
  const size = Math.min(pane.size, max);

  return <main ref={frame} className="relative flex min-h-0 min-w-0 flex-1">
    {host && onScreen && createPortal(
      <button ref={toggle} type="button" disabled={!project} aria-label={label} title={label}
        aria-expanded={shown} aria-controls={shown ? PANEL : undefined} data-testid="project-chat-toggle"
        data-chat-visible={shown || visible} onClick={shown ? close : () => setOpen(true)}
        className={cn(ACTION, "size-8 transition-colors disabled:opacity-40", (shown || visible) && "bg-secondary text-foreground")}>
        <PanelLeft aria-hidden className="h-4 w-4" />
      </button>, host)}
    {(shown || parked === scope) && workspace && project && <aside id={PANEL} hidden={!shown} aria-label={t("ide_threads.chat_panel")}
      data-testid="project-chat" style={{ width: size }}
      className={cn("shrink-0 bg-background", overlay ? "absolute inset-y-0 left-0 z-40 border-r border-border shadow-float" : "relative")}
      onKeyDown={(event) => {
        if (event.key !== "Escape" || event.defaultPrevented || event.nativeEvent.isComposing
          || !event.currentTarget.contains(event.target as Node)) return;
        event.stopPropagation();
        close();
      }}>
      <ProjectChat key={scope} project={project} folder={workspace.path}
        onScreen={onScreen && shown} mainVisible={visible} close={close} />
      {width > MIN_WIDTH && <PaneResizer controls={PANEL} testId="project-chat-resizer" className="absolute inset-y-0 right-0 z-30 translate-x-1/2"
        active={pane.isResizing} title={t("ide_threads.resize_chat_panel")} onPointerDown={pane.startResize}
        onNudge={pane.nudge} onDoubleClick={pane.reset} valueNow={size} valueMin={MIN_WIDTH} valueMax={max} />}
    </aside>}
    <div className="min-h-0 min-w-0 flex-1">{children}</div>
  </main>;
}

/** One independent composer, with the sidebar's project membership and the current checkout. */
function ProjectChat({ project, folder, onScreen, mainVisible, close }: {
  project: IdeProject; folder: string; onScreen: boolean; mainVisible: boolean; close: () => void;
}) {
  const t = useT();
  const root = useRef<HTMLDivElement>(null);
  const [chat] = useState(() => {
    const store = createAgentChatStore("agent", "project-chat");
    const main = useThreadChatStore.getState();
    store.setState(({ draft }) => ({ catalog: main.catalog, catalogStale: true, sessions: main.sessions,
      draft: { ...draft, cwd: folder, computerId: "", cloudRepo: "", cloudBranch: "" } }));
    return store;
  });
  const id = chat((s) => s.activeSessionId);
  const current = chat((s) => s.activeSession);
  const projects = useIdeProjectsStore((s) => s.projects);
  const sessions = useThreadChatStore((s) => s.sessions);
  const started = useIdeThreadsStore((s) => s.projectOf);
  const groups = useThreadGroupsStore((s) => s.groups);
  const archived = useIdeThreadsStore((s) => s.archived);
  const main = useIdeThreadsStore((s) => s.pane ? null : s.selection.sessionId);
  const split = useIdeThreadsStore((s) => s.split);
  const rows = useMemo(() => {
    // The first send can beat the sidebar refresh. Only bridge a session we just filed here.
    const listed = current && started[current.session_id] === project.id && !sessions.some((s) => s.session_id === current.session_id)
      ? [current, ...sessions] : sessions;
    const grouped = threadsByProject(listed, projects, projectsWithGroups(started, groups));
    return (grouped.get(project.id) ?? []).filter((row) => !row.team_id && !(row.session_id in archived)
      && !(mainVisible && (row.session_id === main || split.some((col) => col.sessionId === row.session_id))));
  }, [sessions, current, projects, started, groups, project.id, archived, mainVisible, main, split]);
  const focus = () => root.current?.querySelector("textarea")?.focus();
  const pick = useCallback((next: string | null) => {
    if (!next) {
      if (id) {
        chat.getState().newChat();
        void chat.getState().setDraft({ cwd: folder, computerId: "", cloudRepo: "", cloudBranch: "" });
      }
    } else if (next !== id && rows.some((row) => row.session_id === next)) {
      chat.setState({ sessions: rows });
      chat.getState().openSession(next);
    }
    focus();
  }, [chat, folder, id, rows]);
  useLayoutEffect(() => {
    if (!onScreen || mainVisible) return;
    useProjectChatSidebar.setState({ selection: { projectId: project.id, sessionId: id }, pick }, true);
    return () => useProjectChatSidebar.setState(null, true);
  }, [onScreen, mainVisible, project.id, id, pick]);
  useLayoutEffect(() => {
    if (id && !rows.some((row) => row.session_id === id)) pick("");
  }, [rows, id, pick]);
  useEffect(() => { if (onScreen) focus(); }, [id, onScreen]);
  useEffect(() => {
    if (onScreen) void useThreadChatStore.getState().loadSessions();
  }, [onScreen]);
  useEffect(() => () => {
    const state = chat.getState();
    // Retire an in-flight draft so its eventual creation cannot reconnect an unmounted panel.
    if (state.busy && !state.activeSessionId) state.newChat();
    state.disconnect();
  }, [chat]);

  const add = fill(t("ide_threads.new_thread_in"), { project: project.name });
  return <div ref={root} className="flex h-full min-h-0 flex-col overflow-hidden">
    <header className="flex h-10 shrink-0 items-center gap-1 border-b border-border px-2">
      <BrandedSelect ariaLabel={fill(t("ide_threads.project_chats"), { project: project.name })} testId="project-chat-picker"
        className="h-7 min-w-0 flex-1 border-transparent bg-transparent px-1.5 text-sm shadow-none" value={id ?? ""}
        searchPlaceholder={t("ide_threads.search_threads")} onValueChange={pick}
        options={[{ value: "", label: add, icon: <MessageSquare aria-hidden className="size-4 shrink-0" /> },
          ...rows.map((row) => ({ value: row.session_id, label: threadTitle(row), hint: row.model }))]} />
      <button type="button" className={ACTION} title={add} aria-label={add} data-testid="project-chat-new" onClick={() => pick("")}><Plus className="size-4" /></button>
      <button type="button" className={ACTION} title={t("common.close")} aria-label={t("ide_threads.hide_chat_panel")} data-testid="project-chat-close" onClick={close}><X className="size-4" /></button>
    </header>
    <div className="min-h-0 flex-1">
      <ThreadChatContext.Provider value={chat}>
        <ThreadView onScreen={onScreen} column={{ projectId: project.id, sessionId: id, folder }} />
      </ThreadChatContext.Provider>
    </div>
  </div>;
}
