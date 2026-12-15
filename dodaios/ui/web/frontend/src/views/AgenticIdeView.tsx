import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { FolderPlus, Loader2, Plus, X } from "lucide-react";
import { fill, useT } from "@/i18n";
import { storedVoiceBubbleOpen, storeVoiceBubbleOpen } from "@/components/agentic/voiceBubblePlacement";
import { RUN_ON_AUTO, storeRunOn, storedRunOn } from "@/components/agentic/runOnStorage";
import { FONT_DEFAULT } from "@/components/agentic/paneFont";
import { storePaneStyle, storedPaneStyle, type PaneStyle } from "@/components/agentic/terminalThemes";
import { IdeSidePanelFrame } from "@/components/agentic/sidePanel/IdeSidePanel";
import { isBalancedWorkspace } from "@/components/agentic/workspaceDocking";
import { WorkspaceGridSkeleton } from "@/components/agentic/WorkspaceGridSkeleton";
import { AgentMark } from "@/components/agentic/AgentMark";
import type { CloseTarget } from "@/components/agentic/CloseAgentDialog";
import { leaderPassthrough, PANE_COMMAND_EVENT, PANE_INPUT_EVENT, type IdeHotkeyAction, type PaneCommand, type PaneCommandDetail, type PaneInputDetail } from "@/components/agentic/ideHotkeys";
import { appChord } from "@/store/appChordSettings";
import { computersApi } from "@/lib/computersApi";
import { KEEP_CHECKOUT, prepareGit, type GitPlan } from "@/lib/gitApi";
import { SplitRightIcon, SplitBelowIcon, SplitLeftIcon, SplitAboveIcon } from "@/components/agentic/splitIcons";
import type { PaneSplitDirection } from "@/components/agentic/WorkspaceTerminalHeader";
import { cn } from "@/lib/utils";
import { BrandedSelect } from "@/components/ui/select";
import { useEventStore } from "@/store/events";
import { useIdeChatStore, usePanelWorkspace } from "@/store/ideChat";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { useIdeSkillsStore } from "@/store/ideSkills";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useThreadTerminalsStore } from "@/store/threadTerminals";
import { ThreadColumns } from "@/components/agentic/threads/ThreadColumns";
import { readProjectFeed } from "@/components/agentic/threads/useIdeProjectsFeed";
import { CodeEditorHost } from "@/components/agentic/editor/CodeEditorHost";
import { useCodeEditorStore } from "@/store/codeEditor";
import { openProject } from "@/lib/chatLibraryApi";
import { isWindowPaused, subscribeWindowActivity } from "@/lib/windowActivity";
import {
  activateWorkspace, addTerminal, closeTerminal, closeWorkspace, fetchIdeAgents, fetchIdeProjects, fetchIdeState, renameWorkspace,
  reorderIdeTerminals, restoreIdeWorkspace, startIdeSession, syncAgenticIdeSurface,
  type AgentStatus, type IdeProject, type IdeState, type SessionState, type TerminalState, type WorkspaceCard,
} from "@/lib/agenticIdeApi";
import { reportIdeView } from "@/lib/ideViewApi";

// Heavy terminal, editor, voice, and modal subtrees load on demand so opening
// the IDE in thread mode never parses xterm.js, Monaco chrome, FolderPicker,
// VoiceBubble, or dialog forms upfront.
const RetainedWorkspaceGrid = lazy(() =>
  import("@/components/agentic/RetainedWorkspaceGrid").then((m) => ({ default: m.RetainedWorkspaceGrid })),
);
const ThreadTerminalDrawer = lazy(() =>
  import("@/components/agentic/threads/ThreadTerminalDrawer").then((m) => ({ default: m.ThreadTerminalDrawer })),
);
const CustomCliDialog = lazy(() =>
  import("@/components/agentic/CustomCliDialog").then((m) => ({ default: m.CustomCliDialog })),
);
const ProjectConnectDialog = lazy(() =>
  import("@/components/agentic/ProjectConnectDialog").then((m) => ({ default: m.ProjectConnectDialog })),
);
const WorkspaceOptionsDialog = lazy(() =>
  import("@/components/agentic/WorkspaceOptionsDialog").then((m) => ({ default: m.WorkspaceOptionsDialog })),
);
const CloseAgentDialog = lazy(() =>
  import("@/components/agentic/CloseAgentDialog").then((m) => ({ default: m.CloseAgentDialog })),
);
const IdeHotkeyMenu = lazy(() =>
  import("@/components/agentic/IdeHotkeyMenu").then((m) => ({ default: m.IdeHotkeyMenu })),
);
const GitCheckoutPicker = lazy(() =>
  import("@/components/agentic/git/GitCheckoutPicker").then((m) => ({ default: m.GitCheckoutPicker })),
);
const GitPanelDialog = lazy(() =>
  import("@/components/agentic/git/GitPanelDialog").then((m) => ({ default: m.GitPanelDialog })),
);
const VoiceBubble = lazy(() =>
  import("@/components/agentic/VoiceBubble").then((m) => ({ default: m.VoiceBubble })),
);
const WorkspaceAgentSetup = lazy(() =>
  import("@/components/agentic/WorkspaceAgentSetup").then((m) => ({ default: m.WorkspaceAgentSetup })),
);
const RunOnPicker = lazy(() =>
  import("@/components/agentic/RunOnPicker").then((m) => ({ default: m.RunOnPicker })),
);

const APPEARANCE_KEY = "jarvis.agenticIde.terminalAppearance";
const SPLIT_DIRECTION_KEY = "jarvis.agenticIde.splitDirection";
const EMPTY_WORKSPACES: NonNullable<IdeState["workspaces"]> = [];

/** Each direction's words are locale keys (`ide_view.split_<key>…`), translated where rendered. */
const SPLIT_DIRECTIONS: { id: PaneSplitDirection; key: string; Icon: typeof SplitRightIcon }[] = [
  { id: "right", key: "right", Icon: SplitRightIcon },
  { id: "down", key: "down", Icon: SplitBelowIcon },
  { id: "left", key: "left", Icon: SplitLeftIcon },
  { id: "above", key: "up", Icon: SplitAboveIcon },
];

const isSplitDirection = (value: unknown): value is PaneSplitDirection =>
  SPLIT_DIRECTIONS.some((item) => item.id === value);

/** The computer every pane of a workspace runs on, or null when it runs here (or mixed). */
function workspaceRunsOn(terminals: readonly TerminalState[]): string | null {
  const places = new Set(terminals.map((terminal) => terminal.computer_id || ""));
  const [only] = [...places];
  return places.size === 1 && only ? only : null;
}

/** The direction last picked in the dialog; storage may be blocked, so never throw. */
function storedSplitDirection(): PaneSplitDirection {
  try {
    const stored = localStorage.getItem(SPLIT_DIRECTION_KEY);
    return isSplitDirection(stored) ? stored : "right";
  } catch { return "right"; }
}
function storeSplitDirection(direction: PaneSplitDirection): void {
  try { localStorage.setItem(SPLIT_DIRECTION_KEY, direction); } catch { /* a convenience only */ }
}

/**
 * A workspace the user switched to that the server has not confirmed yet, as
 * the stage shows it meanwhile. `session` is the grid as this window last saw
 * it; null when it never showed this workspace, and a skeleton stands in.
 */
interface PendingFront {
  id: string;
  name: string;
  folder: string;
  panes: number;
  session: SessionState | null;
}

function sameJson(left: unknown, right: unknown): boolean {
  return left === right || JSON.stringify(left) === JSON.stringify(right);
}

/**
 * The server's state, keeping every object this window already holds that is
 * unchanged. A confirmed switch then re-renders nothing: the grid already
 * shows that very session, and a fresh copy of it would wake every pane.
 */
function keepUnchanged(current: IdeState | null, next: IdeState, known: SessionState | undefined): IdeState {
  const session = next.session && known && known.id === next.session.id && sameJson(known, next.session) ? known : next.session;
  const workspaces = current && sameJson(current.workspaces, next.workspaces) ? current.workspaces : next.workspaces;
  const kept = session === next.session && workspaces === next.workspaces ? next : { ...next, session, workspaces };
  return current && sameJson(current, kept) ? current : kept;
}

/**
 * The sidebar's list after the server answered a switch: a reopened workspace
 * is open again, with its pane count. Returns the same list when nothing the
 * tree shows changed, so the tree does not re-render for a plain switch.
 */
function withOpenCards(projects: IdeProject[], cards: readonly WorkspaceCard[]): IdeProject[] {
  const open = new Map(cards.map((card) => [card.id, card]));
  let changed = false;
  const next = projects.map((project) => {
    let touched = false;
    const workspaces = project.workspaces.map((workspace) => {
      const card = open.get(workspace.id);
      if (!card || (workspace.status === "open" && workspace.name === card.name
        && workspace.terminals === card.terminals && workspace.live_terminals === card.live_terminals)) return workspace;
      touched = true;
      return { ...workspace, name: card.name, terminals: card.terminals, live_terminals: card.live_terminals, status: "open" as const };
    });
    if (!touched) return project;
    changed = true;
    return { ...project, workspaces };
  });
  return changed ? next : projects;
}

export interface AgenticIdeViewProps { onScreen?: boolean }

/** Project and workspace navigation is shared with Sidebar; PTY tiles stay mounted by stable session ID. */
export function AgenticIdeView({ onScreen = true }: AgenticIdeViewProps) {
  const pushToast = useEventStore((state) => state.pushToast);
  const action = useIdeProjectsStore((state) => state.action);
  const publishProjects = useIdeProjectsStore((state) => state.publish);
  const refreshRequest = useIdeProjectsStore((state) => state.refreshRequest);
  const setWorkspace = useIdeChatStore((state) => state.setWorkspace);
  const setWorkspaces = useIdeChatStore((state) => state.setWorkspaces);
  const paneRequest = useIdeChatStore((state) => state.paneRequest);
  const setStagedPane = useIdeChatStore((state) => state.setStagedPane);
  // Grid of terminals, or one thread at a time (see store/ideThreads).
  const layout = useIdeThreadsStore((state) => state.layout);
  const threads = layout === "threads";
  // Mount each surface on first visit and keep it warm behind the other so
  // switching between Chat and Grid never tears down timelines, scroll state,
  // side-column sockets, or live PTY panes — while opening in Chat never pays
  // for xterm.js until Grid mode is actually visited.
  const [threadsMounted, setThreadsMounted] = useState(threads);
  useEffect(() => {
    if (threads) setThreadsMounted(true);
  }, [threads]);
  const [gridMounted, setGridMounted] = useState(!threads);
  useEffect(() => {
    if (!threads) setGridMounted(true);
  }, [threads]);
  const hasThreadShells = useThreadTerminalsStore((state) => state.shells.length > 0);
  // The code editor lies over the grid or the thread; both stay mounted underneath.
  // The editor opens files from the side panel, so it follows the panel's workspace.
  const ideWorkspace = usePanelWorkspace();
  const stagedPane = useIdeChatStore((state) => state.stagedPane);
  const editorShown = useCodeEditorStore((state) => state.visible && state.tabs.some((tab) => tab.workspaceId === ideWorkspace?.id));
  // A maximized side panel (the Verse) covers the grid, which only turns invisible
  // and keeps a narrowed tile. Its panes leave the stage so they neither paint
  // nor size their agents to a strip nobody is reading.
  const panelCoversGrid = useIdeSidePanelStore((state) => state.open && state.maximized);
  // `state` is only ever what the server said. A switch it has not confirmed
  // yet lives in `front`, so a guess is never mistaken for the server's word.
  const [state, setState] = useState<IdeState | null>(null);
  const [front, setFront] = useState<PendingFront | null>(null);
  const [projects, setProjects] = useState<IdeProject[]>([]);
  const [agents, setAgents] = useState<AgentStatus[]>([]);
  const [projectDialog, setProjectDialog] = useState(false);
  const [workspaceProject, setWorkspaceProject] = useState<IdeProject | null>(null);
  const [workspaceName, setWorkspaceName] = useState("");
  const [workspaceAgents, setWorkspaceAgents] = useState<string[]>([]);
  // The git half of "New workspace" and "Add coding agent": keep the checkout,
  // branch, or give the agents a worktree of their own.
  const [workspaceGit, setWorkspaceGit] = useState<GitPlan>(KEEP_CHECKOUT);
  // Where the new workspace's agents run: null = this computer (see RunOnPicker).
  const [workspaceComputer, setWorkspaceComputer] = useState<string | null>(null);
  // Where an added agent runs; preset to where its neighbour runs.
  const [agentComputer, setAgentComputer] = useState<string | null>(null);
  const [agentGit, setAgentGit] = useState<GitPlan>(KEEP_CHECKOUT);
  const [gitOpen, setGitOpen] = useState(false);
  const [selected, setSelected] = useState("");
  const [agentPicker, setAgentPicker] = useState<{ id: string; name: string } | null>(null);
  // "Add your own command" from inside the agent picker: the CLI the user wants
  // is usually missing exactly when they are looking at this list.
  const [customCliOpen, setCustomCliOpen] = useState(false);
  const t = useT();
  // Where the next agent opens: split off `splitAnchor` (a pane call-sign) in
  // `splitDirection`, or — with no anchor — the automatic even grid.
  const [splitDirection, setSplitDirection] = useState<PaneSplitDirection>(storedSplitDirection);
  const [splitAnchor, setSplitAnchor] = useState("");
  const [optionsOpen, setOptionsOpen] = useState(false);
  const [renameOpen, setRenameOpen] = useState(false);
  const [renameValue, setRenameValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [closeRequest, setCloseRequest] = useState<
    { kind: "terminal"; terminal: TerminalState; workspaceId: string } | { kind: "workspace"; workspaceId: string } | null
  >(null);
  const [voiceOpen, setVoiceOpen] = useState(storedVoiceBubbleOpen);
  // One fixed, dense text size (the look of a standalone terminal); the
  // maintainer does not want a per-user zoom for the workspace terminals.
  const fontSize = FONT_DEFAULT;
  const [appearance, setAppearance] = useState<"light" | "dark" | null>(() => {
    const stored = localStorage.getItem(APPEARANCE_KEY);
    return stored === "light" || stored === "dark" ? stored : null;
  });
  const [paneStyle, setPaneStyle] = useState<PaneStyle>(storedPaneStyle);
  const handledAction = useRef(0);
  const handledPaneRequest = useRef(0);
  const refreshEpoch = useRef(0);
  const activationRunning = useRef(false);
  const pendingActivation = useRef<string | null>(null);
  const gridMutations = useRef(0);
  // The grid on screen was changed while its switch was unconfirmed: the
  // server's answer to the switch may predate that change, so read again after.
  const changedDuringSwitch = useRef(false);
  // Every open workspace's grid as this window last saw it: a switch back to
  // one shows it at once, and the server's answer only corrects it.
  const knownSessions = useRef(new Map<string, SessionState>());
  // A pane asked for in a workspace that is still coming to the front.
  const pendingPane = useRef<{ workspaceId: string; pane: string } | null>(null);
  const stateRef = useRef(state);
  stateRef.current = state;
  // The workspace on screen: the one being switched to, else the server's front.
  // Null while a skeleton stands in for a workspace this window never showed.
  const session = front ? front.session : state?.session ?? null;
  // What the grid renders. During a skeleton it keeps the previous workspace,
  // hidden and parked, so its warm panes survive the switch.
  const gridSession = front?.session ?? state?.session ?? null;
  const skeleton = front !== null && front.session === null;
  const codingAgents = agents.filter((agent) => agent.kind !== "shell" && agent.accepts_prompts !== false);
  const installed = codingAgents.filter((agent) => agent.installed);
  // On a connected computer the CLI has to be installed THERE, not here: the
  // server is checked before anything is copied, so every coding CLI is offered.
  // "Automatic" may land on this PC, so it offers only what is installed here.
  const workspaceChoices = workspaceComputer && workspaceComputer !== RUN_ON_AUTO ? codingAgents : installed;
  const agentChoices = agents.filter((agent) =>
    (agent.kind === "shell" || agent.accepts_prompts !== false) && (agentComputer || agent.installed));
  const dialogOpen = projectDialog || workspaceProject !== null || renameOpen || agentPicker !== null;

  useEffect(() => {
    setOptionsOpen(false);
  }, [session?.id]);

  useEffect(() => {
    // The custom-CLI form sits above the agent picker and owns its own focus and
    // Escape; trapping keys for the picker underneath would steal them.
    if (!dialogOpen || projectDialog || customCliOpen) return;
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const dialog = document.querySelector<HTMLElement>("[data-ide-dialog]");
    if (!dialog) return;
    const focusable = () => [...dialog.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])')];
    (dialog.querySelector<HTMLElement>("[data-autofocus]") ?? focusable()[0] ?? dialog).focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        // A field that backs out of itself on Escape (the folder picker's path
        // and new-folder fields) gets the key instead of the whole dialog closing.
        if (event.target instanceof Element && event.target.closest("[data-escape-local]")) return;
        event.preventDefault();
        if ((workspaceProject || projectDialog) && busy) { event.stopPropagation(); return; }
        setProjectDialog(false); setWorkspaceProject(null); setRenameOpen(false); setAgentPicker(null);
        return;
      }
      if (event.key !== "Tab") return;
      const items = focusable();
      if (items.length === 0) { event.preventDefault(); dialog.focus(); return; }
      const first = items[0], last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    };
    document.addEventListener("keydown", onKeyDown, true);
    return () => { document.removeEventListener("keydown", onKeyDown, true); previous?.focus(); };
  }, [dialogOpen, projectDialog, workspaceProject, renameOpen, agentPicker, busy, customCliOpen]);

  const lastStateSnapshot = useRef("");
  const lastProjectsSnapshot = useRef("");

  const pendingRead = useRef<number | null>(null);
  const refresh = useCallback(async (mode: "poll" | "requested" | "recovery" = "requested") => {
    const blocked = () => mode !== "recovery" && (activationRunning.current || gridMutations.current > 0);
    // A slow read must still get to publish when a poll or focus event fires.
    // Mutations and explicit refreshes keep their own newer epoch.
    if (blocked() || (mode === "poll" && pendingRead.current === refreshEpoch.current)) return;
    const epoch = ++refreshEpoch.current;
    pendingRead.current = epoch;
    const superseded = () => epoch !== refreshEpoch.current || pendingActivation.current || blocked();
    const readListing = async () => {
      const listing = await (mode === "poll" ? readProjectFeed() : fetchIdeProjects());
      // On a cold start no grid exists to pair yet. Let Chat use the same
      // project tree as the sidebar while the terminal registry catches up.
      if (!superseded() && !useIdeProjectsStore.getState().loaded
        && useIdeThreadsStore.getState().layout === "threads") {
        publishProjects(listing.projects, listing.active_workspace_id);
      }
      return listing;
    };
    try {
      let [nextState, listing] = await Promise.all([fetchIdeState(), readListing()]);
      if (superseded()) return;
      // A workspace switch can fall between the two reads. Never publish a tree
      // whose active row disagrees with the grid it is paired with.
      if (nextState.active_id !== listing.active_workspace_id) {
        [nextState, listing] = await Promise.all([fetchIdeState(), fetchIdeProjects()]);
        if (superseded() || nextState.active_id !== listing.active_workspace_id) return;
      }
      const nextStateKey = JSON.stringify(nextState);
      if (nextStateKey !== lastStateSnapshot.current) {
        lastStateSnapshot.current = nextStateKey;
        setState(nextState);
      }
      const nextProjectsKey = JSON.stringify({
        projects: listing.projects,
        active: listing.active_workspace_id,
      });
      if (nextProjectsKey !== lastProjectsSnapshot.current) {
        lastProjectsSnapshot.current = nextProjectsKey;
        setProjects(listing.projects);
        const published = useIdeProjectsStore.getState();
        if (published.projects !== listing.projects || published.activeWorkspaceId !== listing.active_workspace_id) {
          publishProjects(listing.projects, listing.active_workspace_id);
        }
      }
    } finally {
      if (pendingRead.current === epoch) pendingRead.current = null;
    }
  }, [publishProjects]);

  const beginGridMutation = useCallback(() => {
    gridMutations.current += 1;
    ++refreshEpoch.current;
    if (activationRunning.current) changedDuringSwitch.current = true;
  }, []);
  const endGridMutation = useCallback(() => {
    gridMutations.current = Math.max(0, gridMutations.current - 1);
    ++refreshEpoch.current;
    if (gridMutations.current === 0) void refresh().catch((error) => pushToast("error", (error as Error).message));
  }, [refresh, pushToast]);

  useEffect(() => {
    void fetchIdeAgents(true).then((response) => setAgents(response.agents)).catch((error) => pushToast("error", (error as Error).message));
  }, [pushToast]);

  // Remember each grid the server shows, and forget workspaces that closed: a
  // closed one comes back through a restore, never from a stale copy.
  const serverSession = state?.session ?? null;
  useEffect(() => {
    if (serverSession) knownSessions.current.set(serverSession.id, serverSession);
  }, [serverSession]);
  const openWorkspaceCards = state?.workspaces;
  useEffect(() => {
    if (!openWorkspaceCards) return;
    const open = new Set(openWorkspaceCards.map((workspace) => workspace.id));
    if (serverSession) open.add(serverSession.id);
    for (const id of knownSessions.current.keys()) if (!open.has(id)) knownSessions.current.delete(id);
  }, [openWorkspaceCards, serverSession]);

  // The side panel follows the workspace on screen, a skeleton's included. Set
  // only when it changes: every subscriber of the panel wakes on each call.
  const shownId = front?.id ?? session?.id ?? "";
  const shownName = session ? session.name ?? session.project.name : front?.name ?? "";
  const shownFolder = session?.folder ?? front?.folder ?? "";
  useEffect(() => {
    setWorkspace(shownId ? { id: shownId, name: shownName, path: shownFolder } : null);
  }, [shownId, shownName, shownFolder, setWorkspace]);
  const frontId = front?.id ?? null;
  useEffect(() => {
    setWorkspaces((state?.workspaces ?? []).map((workspace) => ({ id: workspace.id, name: workspace.name, folder: workspace.folder,
      active: frontId ? workspace.id === frontId : workspace.active })));
  }, [state?.workspaces, frontId, setWorkspaces]);
  useEffect(() => {
    if (!session) return;
    // A pane jumped to from the agents list or by voice, once its workspace is on screen.
    const asked = pendingPane.current?.workspaceId === session.id ? pendingPane.current.pane : null;
    if (asked !== null) {
      pendingPane.current = null;
      if (session.terminals.some((terminal) => terminal.name === asked)) { setSelected(asked); return; }
    }
    if (!session.terminals.some((terminal) => terminal.name === selected)) {
      // The pane the workspace was left on, when it still exists; else the first.
      const focused = session.terminals.find((terminal) => terminal.name === session.focused);
      setSelected(focused?.name ?? session.terminals[0]?.name ?? "");
    }
  }, [session, selected]);

  // Report the selected pane: it is the voice/prompt target, and the backend
  // saves it with the workspace so a reopened app restores the focus.
  const sessionId = session?.id ?? "";
  // The Skills tab pastes into the selected pane when a card's button is used.
  useEffect(() => {
    useIdeSkillsStore.getState().setTarget(sessionId && selected ? { workspaceId: sessionId, pane: selected } : null);
  }, [sessionId, selected]);
  useEffect(() => () => useIdeSkillsStore.getState().setTarget(null), []);
  useEffect(() => {
    void reportIdeView(threads ? "chat" : "grid", onScreen)
      .catch((error) => console.warn("Agentic IDE view report failed:", error));
  }, [onScreen, threads]);
  // The backend takes this only from its front workspace, so a switch reports
  // once the server has confirmed it; sent earlier it would be refused.
  const confirmed = front === null;
  useEffect(() => {
    if (!sessionId || !selected || !confirmed) return;
    void syncAgenticIdeSurface({ workspaceId: sessionId, view: threads ? "chat" : "grid", onScreen, terminal: null, promptTarget: selected })
      .catch((error) => console.warn("Agentic IDE focus report failed:", error));
  }, [sessionId, selected, onScreen, threads, confirmed]);

  const run = useCallback(async (work: () => Promise<void>) => {
    ++refreshEpoch.current; // invalidate reads started before this mutation
    if (activationRunning.current) changedDuringSwitch.current = true;
    setBusy(true);
    try { await work(); await refresh(); }
    catch (error) { pushToast("error", (error as Error).message); }
    finally { setBusy(false); }
  }, [pushToast, refresh]);

  /**
   * Put the asked workspace on the stage now, from what this window knows: its
   * grid as last seen, else a skeleton of its panes. True when its real grid
   * is showing, so nothing is left to wait for but the server's confirmation.
   */
  const showNow = useCallback((workspaceId: string): boolean => {
    const store = useIdeProjectsStore.getState();
    const listed = store.projects.flatMap((project) => project.workspaces).find((workspace) => workspace.id === workspaceId);
    const current = stateRef.current;
    // The sidebar highlights the row the stage shows, not the one the server last confirmed.
    if (store.loaded && store.activeWorkspaceId !== workspaceId) publishProjects(store.projects, workspaceId);
    if (current?.session?.id === workspaceId) { setFront(null); return true; }
    const card = current?.workspaces?.find((workspace) => workspace.id === workspaceId);
    const known = listed?.status === "closed" ? undefined : knownSessions.current.get(workspaceId);
    setFront({
      id: workspaceId,
      name: known ? known.name ?? known.project.name : listed?.name ?? card?.name ?? "",
      folder: known?.folder ?? listed?.folder ?? card?.folder ?? "",
      panes: known?.terminals.length ?? listed?.terminals ?? card?.terminals ?? 1,
      session: known ?? null,
    });
    return Boolean(known);
  }, [publishProjects]);

  const activateFromTree = useCallback(async (workspaceId: string) => {
    // Nothing on screen waits for the server: the stage changes in this frame
    // and the server's answer reconciles it. Reads started before the click
    // describe the workspace being left, so they are void.
    ++refreshEpoch.current;
    const shown = showNow(workspaceId);
    pendingActivation.current = workspaceId;
    // The sidebar's spinner says a workspace is still on its way; a grid that
    // is already on screen has nothing left to say.
    useIdeProjectsStore.getState().setPendingWorkspaceId(shown ? null : workspaceId);
    if (activationRunning.current) return;
    activationRunning.current = true;
    changedDuringSwitch.current = false;
    let lastAttempt = workspaceId;
    try {
      while (pendingActivation.current) {
        const targetId = pendingActivation.current;
        lastAttempt = targetId;
        pendingActivation.current = null;
        const target = useIdeProjectsStore.getState().projects.flatMap((project) => project.workspaces).find((workspace) => workspace.id === targetId);
        const restoring = target?.status === "closed";
        try {
          const next = restoring ? await restoreIdeWorkspace(targetId) : await activateWorkspace(targetId);
          // A newer click is waiting: finish the switch in order, but never
          // paint the superseded workspace or publish it as current context.
          if (pendingActivation.current) continue;
          ++refreshEpoch.current;
          // The answer carries the whole state: the grid, and every open
          // workspace's card for the sidebar. No second read is needed.
          lastStateSnapshot.current = JSON.stringify(next);
          const known = next.session ? knownSessions.current.get(next.session.id) : undefined;
          // A change made on the shown grid meanwhile is newer than this answer.
          const answer = changedDuringSwitch.current && known && next.session ? { ...next, session: known } : next;
          setState((current) => keepUnchanged(current, answer, known));
          setFront(null);
          const store = useIdeProjectsStore.getState();
          if (store.loaded) {
            const listed = withOpenCards(store.projects, next.workspaces ?? []);
            setProjects(listed);
            if (listed !== store.projects || store.activeWorkspaceId !== next.active_id) publishProjects(listed, next.active_id);
          }
        } catch (error) {
          pushToast("error", (error as Error).message);
          // A superseded activation may already have changed the backend.
          // Reconcile before clearing the pending marker; refresh's guards
          // discard this snapshot if another workspace click arrives meanwhile.
          if (!pendingActivation.current) {
            // The sidebar shows this window's guess: republish the server's
            // list even when it equals the last one read.
            lastProjectsSnapshot.current = "";
            try { await refresh("recovery"); }
            catch (refreshError) { pushToast("error", (refreshError as Error).message); }
            if (!pendingActivation.current) setFront(null);
          }
        }
      }
    } finally {
      activationRunning.current = false;
      if (useIdeProjectsStore.getState().pendingWorkspaceId === lastAttempt) useIdeProjectsStore.getState().setPendingWorkspaceId(null);
      // Its own read after the change stood down while the switch ran.
      if (changedDuringSwitch.current) {
        changedDuringSwitch.current = false;
        void refresh().catch((error) => pushToast("error", (error as Error).message));
      }
    }
  }, [publishProjects, pushToast, refresh, showNow]);

  // Declared before the reads below on purpose: when a click brings this view
  // on screen and switches in one go, the switch starts first and the on-screen
  // read stands down instead of fetching a grid the switch replaces at once.
  useEffect(() => {
    if (!action || handledAction.current === action.nonce) return;
    // An action asked for before this view had read its projects waits for them
    // (the sidebar can ask from any page, and the view then loads for it). A
    // switch only needs to know whether the workspace is open, which the
    // sidebar's list already says, and its answer carries the whole state.
    const switchNow = action.kind === "activate-workspace" && useIdeProjectsStore.getState().loaded;
    if (state === null && !switchNow) return;
    handledAction.current = action.nonce;
    if (action.kind === "connect-project") { setProjectDialog(true); return; }
    if (action.kind === "workspace-options") { if (action.workspaceId === session?.id) setOptionsOpen(true); return; }
    if (action.kind === "git-panel") {
      // The panel follows the ACTIVE workspace: bring the asked one to the front first.
      if (action.workspaceId !== session?.id) void activateFromTree(action.workspaceId);
      setGitOpen(true);
      return;
    }
    if (action.kind === "toggle-voice") {
      setVoiceOpen((current) => { const next = !current; storeVoiceBubbleOpen(next); return next; });
      return;
    }
    if (action.kind === "new-workspace") {
      const project = projects.find((entry) => entry.id === action.projectId);
      if (project) {
        setWorkspaceProject(project); setWorkspaceName(""); setWorkspaceAgents([installed[0]?.name ?? ""]);
        setWorkspaceGit(action.worktree ? { mode: "new_worktree", branch: "", base: "" } : KEEP_CHECKOUT);
        setWorkspaceComputer(storedRunOn(project.id));
      }
      return;
    }
    void activateFromTree(action.workspaceId);
  }, [action, activateFromTree, installed, projects, session?.id, state === null]);

  useEffect(() => {
    void refresh(refreshRequest ? "requested" : "poll").catch((error) => pushToast("error", (error as Error).message));
  }, [refreshRequest, refresh, pushToast]);

  // While this view is on screen it reads the project list itself; the sidebar reads it otherwise.
  useEffect(() => {
    useIdeProjectsStore.getState().setViewLive(onScreen);
    return () => useIdeProjectsStore.getState().setViewLive(false);
  }, [onScreen]);

  useEffect(() => {
    if (!onScreen) return;
    const poll = () => {
      if (isWindowPaused() || document.hidden) return;
      void refresh("poll").catch((error) => console.warn("Agentic IDE state refresh failed:", error));
    };
    poll();
    const timer = window.setInterval(poll, 4000);
    const unsub = subscribeWindowActivity(poll);
    return () => {
      window.clearInterval(timer);
      unsub();
    };
  }, [onScreen, refresh]);

  const connect = async (projectPath: string, projectName?: string) => {
    if (!projectPath) throw new Error(t("ide_view.choose_folder"));
    const project = await openProject(projectPath, projectName);
    const listing = await fetchIdeProjects();
    setProjects(listing.projects);
    publishProjects(listing.projects, listing.active_workspace_id);
    const found = listing.projects.find((entry) => entry.id === project.id);
    // In the thread layout a new project starts a thread, not a workspace.
    if (found && useIdeThreadsStore.getState().layout === "threads") { useIdeThreadsStore.getState().newThread(found.id); setProjectDialog(false); return; }
    if (found) { setWorkspaceProject(found); setWorkspaceAgents([installed[0]?.name ?? ""]); setWorkspaceGit(KEEP_CHECKOUT); setWorkspaceComputer(storedRunOn(found.id)); }
    setProjectDialog(false);
  };

  const notify = useCallback((message: string) => pushToast("success", message), [pushToast]);

  const createWorkspace = () => void run(async () => {
    if (!workspaceProject || workspaceAgents.length === 0 || workspaceAgents.some((agent) => !agent)) throw new Error(t("ide_view.choose_agent_every"));
    storeRunOn(workspaceProject.id, workspaceComputer);
    // Both before the workspace opens, and side by side: neither answer depends
    // on the other. "Automatic" settles on one machine now, by the shares set
    // under Settings, Computers; a new branch or worktree decides WHICH folder
    // the agents start in (the worktree is made here, also for another computer).
    const [runsOn, prepared] = await Promise.all([
      workspaceComputer === RUN_ON_AUTO ? computersApi.pickPlacement({ agents: workspaceAgents }) : workspaceComputer,
      workspaceGit.mode === "current" ? null : prepareGit(workspaceProject.path, workspaceGit),
    ]);
    const ownCheckout = workspaceGit.mode === "new_worktree" || workspaceGit.mode === "open_worktree";
    const next = await startIdeSession(prepared?.folder ?? workspaceProject.path, workspaceAgents.map((agent) => ({ agent })), {
      projectId: workspaceProject.id, name: workspaceName.trim() || (ownCheckout && prepared?.branch ? prepared.branch : undefined),
      computerId: runsOn ?? undefined,
      onMessage: notify,
    });
    setState(next);
    setWorkspaceProject(null);
    if (prepared?.message) pushToast("success", prepared.message);
  });

  // An agent with a worktree of its own opens as its own workspace tab in that
  // worktree, grouped under the same project, so its files never collide with
  // the agents sharing the original checkout.
  const addAgentInWorktree = (agentName: string, plan: GitPlan, computerId: string | null) => void run(async () => {
    if (!session) return;
    const prepared = await prepareGit(session.folder, plan);
    setState(await startIdeSession(prepared.folder, [{ agent: agentName }], {
      projectId: session.project_id ?? undefined, name: prepared.branch || undefined,
      computerId: computerId ?? undefined, onMessage: notify,
    }));
    if (prepared.message) pushToast("success", prepared.message);
  });
  // A worktree opened from the Git panel runs where the workspace it came from runs.
  const openWorktreeWorkspace = (path: string, branch: string) => void run(async () => {
    const computerId = session ? workspaceRunsOn(session.terminals) : null;
    const agent = (computerId ? codingAgents : installed)[0]?.name;
    if (!agent) throw new Error(t("ide_view.connect_agent_clis"));
    setState(await startIdeSession(path, [{ agent }], {
      projectId: session?.project_id ?? undefined, name: branch || undefined,
      computerId: computerId ?? undefined, onMessage: notify,
    }));
  });
  const newWorktreeWorkspace = () => {
    const project = projects.find((entry) => entry.id === session?.project_id);
    if (!project) { pushToast("error", t("ide_view.no_project")); return; }
    setWorkspaceProject(project); setWorkspaceName(""); setWorkspaceAgents([installed[0]?.name ?? ""]);
    setWorkspaceGit({ mode: "new_worktree", branch: "", base: "" });
    setWorkspaceComputer(session ? workspaceRunsOn(session.terminals) : storedRunOn(project.id));
  };

  const addAgent = (
    agentName: string,
    workspaceId: string,
    anchorName?: string,
    direction: PaneSplitDirection = "down",
    computerId: string | null = null,
    onDone?: () => void,
  ) => void run(async () => {
    const wasBalanced = session?.id === workspaceId && isBalancedWorkspace(session.layout, session.terminals);
    const hasExplicitAnchor = Boolean(anchorName);
    // "This PC" is said out loud only where it differs from the default: in a
    // workspace with remote panes, an omitted choice would follow them.
    const anyRemote = Boolean(session?.terminals.some((terminal) => terminal.computer_id));
    let next = await addTerminal({
      workspace_id: workspaceId,
      agent: agentName,
      anchor: anchorName || undefined,
      direction,
      ...(computerId ? { computer_id: computerId } : anyRemote ? { computer_id: null } : {}),
    }, { onMessage: notify });
    onDone?.();
    // Grow an automatic grid evenly when adding without an explicit anchor;
    // a custom arrangement is always kept — it has no size limit.
    if (next.id === workspaceId && next.terminals.length > 1 && wasBalanced && !hasExplicitAnchor) {
      const balanced = await reorderIdeTerminals(next.id, next.terminals.map((terminal) => terminal.history_id ?? terminal.key));
      next = balanced.session ?? next;
    }
    setState((current) => current?.session?.id === next.id ? { ...current, session: next } : current);
  });

  // Closing asks first in an in-app dialog, never window.confirm (the shell
  // shows that as an unstyled host-named box in the OS language).
  const sessionIdRef = useRef(sessionId);
  sessionIdRef.current = sessionId;
  const closeAgent = useCallback((terminal: TerminalState) => {
    const currentId = sessionIdRef.current;
    if (currentId) setCloseRequest({ kind: "terminal", terminal, workspaceId: currentId });
  }, []);
  const handleGridChanged = useCallback((next: SessionState) => {
    // A grid shown ahead of the server's confirmation can already be changed.
    knownSessions.current.set(next.id, next);
    setFront((current) => current?.session?.id === next.id ? { ...current, session: next } : current);
    setState((current) => current?.session?.id === next.id ? { ...current, session: next } : current);
  }, []);
  // The grid reads only who the other workspaces are (a pane can move to one).
  // Their cards also carry activity and the front flag, which change on every
  // switch and poll; handing those over would re-render every pane each time.
  const workspaceChoicesKey = JSON.stringify((state?.workspaces ?? EMPTY_WORKSPACES).map(({ id, name, folder }) => ({ id, name, folder })));
  const workspaceList = useMemo(() => JSON.parse(workspaceChoicesKey) as { id: string; name: string; folder: string }[], [workspaceChoicesKey]);
  const workspaceIds = useMemo(() => state?.workspaces?.map((workspace) => workspace.id), [state?.workspaces]);
  const confirmClose = () => void run(async () => {
    const request = closeRequest;
    if (!request) return;
    try {
      if (request.kind === "terminal") {
        await closeTerminal(request.terminal.history_id ? `pane:${request.terminal.history_id}` : request.terminal.name, request.workspaceId);
      } else {
        setState(await closeWorkspace(request.workspaceId));
      }
    } finally { setCloseRequest(null); }
  });

  const saveAppearance = (next: "light" | "dark" | null) => { setAppearance(next); if (next) localStorage.setItem(APPEARANCE_KEY, next); else localStorage.removeItem(APPEARANCE_KEY); };
  const savePaneStyle = (next: PaneStyle) => { setPaneStyle(next); storePaneStyle(next); };
  const balanceLayout = () => void run(async () => {
    if (!session) return;
    const next = await reorderIdeTerminals(session.id, session.terminals.map((terminal) => terminal.history_id ?? terminal.key));
    setState((current) => current?.session?.id === next.session?.id ? next : current);
  });
  // A pane's own menu names the pane and direction. The workspace "+" names
  // neither (and may pass a click event): an automatic even grid then stays
  // automatic, a hand-arranged one splits the selected pane in the last
  // direction the user picked. The dialog shows both and lets the user change it.
  const openAgentPicker = useCallback((anchor?: unknown, direction?: PaneSplitDirection) => {
    if (!session) return;
    const named = typeof anchor === "string" ? anchor.trim() : "";
    const pane = named || (isBalancedWorkspace(session.layout, session.terminals) ? "" : selected);
    setSplitAnchor(session.terminals.some((terminal) => terminal.name === pane) ? pane : "");
    setSplitDirection(isSplitDirection(direction) ? direction : storedSplitDirection());
    setAgentGit(KEEP_CHECKOUT);
    // A new agent runs where the pane it opens beside runs, else where the
    // whole workspace runs; the dialog lets the user pick another place.
    const anchorPane = session.terminals.find((terminal) => terminal.name === pane);
    setAgentComputer(anchorPane ? anchorPane.computer_id || null : workspaceRunsOn(session.terminals));
    setAgentPicker({ id: session.id, name: session.name ?? session.project.name });
  }, [session, selected]);
  // The chosen direction beside the chosen pane; null without an anchor (the
  // agent then joins the grid). Every direction fits: a workspace has no size limit.
  const pickerAnchorKey = session?.terminals.find((terminal) => terminal.name === splitAnchor)?.key;
  const effectiveDirection = pickerAnchorKey ? splitDirection : null;
  const closeVoice = () => { setVoiceOpen(false); storeVoiceBubbleOpen(false); };
  // The same switch as a click in the sidebar; the pane is selected as soon as
  // its workspace is on screen.
  const jumpToPane = (workspaceId: string, pane: string) => {
    if (workspaceId === session?.id) { setSelected(pane); return; }
    pendingPane.current = { workspaceId, pane };
    void activateFromTree(workspaceId);
  };
  useEffect(() => {
    if (!paneRequest || handledPaneRequest.current === paneRequest.nonce) return;
    handledPaneRequest.current = paneRequest.nonce;
    jumpToPane(paneRequest.workspaceId, paneRequest.pane);
  }, [paneRequest, jumpToPane]);
  useEffect(() => {
    setStagedPane(session ? selected : null);
  }, [session, selected, setStagedPane]);
  const saveWorkspaceName = () => void run(async () => {
    if (!session || !renameValue.trim()) return;
    setState(await renameWorkspace(session.id, renameValue.trim()));
    setRenameOpen(false);
  });
  const stopWorkspace = () => {
    if (session) setCloseRequest({ kind: "workspace", workspaceId: session.id });
  };
  // Ctrl+B, then a key (see components/agentic/ideHotkeys): the IDE's
  // key menu. Pane commands go to the grid that owns the pane; the rest are
  // the same calls the buttons and the sidebar make.
  const hotkeysEnabled = onScreen && !threads && !dialogOpen && !optionsOpen && !gitOpen && !closeRequest;
  const hotkeyAgents = installed.map((agent) => ({ name: agent.name, label: agent.display_name }));
  const sendPaneCommand = (command: PaneCommand) => {
    if (!session || !selected) return;
    const detail: PaneCommandDetail = { workspaceId: session.id, pane: selected, command };
    window.dispatchEvent(new CustomEvent(PANE_COMMAND_EVENT, { detail }));
  };
  const openWorkspaces = state?.workspaces ?? [];
  const goToWorkspace = (index: number) => {
    const target = openWorkspaces[index];
    if (!target) { pushToast("info", fill(t("ide_view.no_workspace_n"), { number: index + 1 })); return; }
    if (target.id !== session?.id) void activateFromTree(target.id);
  };
  const runHotkey = (hotkey: IdeHotkeyAction): void => {
    switch (hotkey.kind) {
      case "split": {
        // tmux/herdr split: the new pane runs what the focused pane runs.
        const focused = session?.terminals.find((terminal) => terminal.name === selected);
        const agent = focused?.agent ?? installed[0]?.name;
        if (!agent) { openAgentPicker(); return; }
        runHotkey({ kind: "spawn", agent, direction: hotkey.direction });
        return;
      }
      case "spawn": {
        if (!session) { setProjectDialog(true); return; }
        const anchor = session.terminals.find((terminal) => terminal.name === selected);
        // A workspace has no size limit: beside the selected pane always fits.
        const fits = Boolean(anchor && hotkey.direction);
        addAgent(hotkey.agent, session.id, fits ? anchor!.name : undefined, fits ? hotkey.direction! : "down",
          anchor ? anchor.computer_id || null : workspaceRunsOn(session.terminals));
        return;
      }
      case "agent-picker": openAgentPicker(); return;
      case "focus-pane": sendPaneCommand({ kind: "focus", direction: hotkey.direction }); return;
      case "swap-pane": sendPaneCommand({ kind: "swap", direction: hotkey.direction }); return;
      case "maximize-pane": sendPaneCommand({ kind: "maximize" }); return;
      case "fork-pane": sendPaneCommand({ kind: "fork" }); return;
      case "rename-pane": return; // the menu asks for the name itself
      case "close-pane": {
        const terminal = session?.terminals.find((entry) => entry.name === selected);
        if (terminal) closeAgent(terminal);
        return;
      }
      case "balance": balanceLayout(); return;
      case "toggle-voice": setVoiceOpen((current) => { const next = !current; storeVoiceBubbleOpen(next); return next; }); return;
      case "workspace-index": goToWorkspace(hotkey.index); return;
      case "workspace-step": {
        if (openWorkspaces.length < 2) return;
        const at = Math.max(0, openWorkspaces.findIndex((workspace) => workspace.id === session?.id));
        goToWorkspace((at + hotkey.step + openWorkspaces.length) % openWorkspaces.length);
        return;
      }
      case "new-workspace": {
        const project = projects.find((entry) => entry.id === session?.project_id);
        if (!project) { setProjectDialog(true); return; }
        setWorkspaceProject(project); setWorkspaceName(""); setWorkspaceAgents([installed[0]?.name ?? ""]);
        setWorkspaceGit(KEEP_CHECKOUT); setWorkspaceComputer(storedRunOn(project.id));
        return;
      }
      case "new-worktree-workspace": newWorktreeWorkspace(); return;
      case "rename-workspace":
        if (session) { setRenameValue(session.name ?? session.project.name); setRenameOpen(true); }
        return;
      case "close-workspace": stopWorkspace(); return;
      case "git-panel": if (session) setGitOpen(true); return;
      case "workspace-options": if (session) setOptionsOpen(true); return;
      case "connect-project": setProjectDialog(true); return;
    }
  };
  const closeTarget: CloseTarget | null = !closeRequest ? null
    : closeRequest.kind === "terminal"
      ? { kind: "terminal", name: closeRequest.terminal.name, agent: closeRequest.terminal.agent, displayName: closeRequest.terminal.display_name }
      : { kind: "workspace", name: session?.name ?? session?.project.name ?? t("ide_view.workspace_fallback"),
        agents: (session?.terminals ?? []).map((terminal) => ({ agent: terminal.agent, displayName: terminal.display_name })) };

  return <div className="relative flex h-full min-h-0 flex-col bg-background text-foreground" data-testid="igentic-ide">
    {optionsOpen && !!session && (
      <Suspense fallback={null}>
        <WorkspaceOptionsDialog open onOpenChange={setOptionsOpen} workspace={session.name ?? session.project.name ?? ""}
          count={session.terminals.length} busy={busy} canAdd={agents.some((agent) => agent.installed && (agent.kind === "shell" || agent.accepts_prompts !== false))}
          onAdd={openAgentPicker} onBalance={balanceLayout} onRename={() => { setRenameValue(session.name ?? session.project.name ?? ""); setRenameOpen(true); }}
          onClose={stopWorkspace} onGit={() => setGitOpen(true)} appearance={appearance} onAppearance={saveAppearance}
          paneStyle={paneStyle} onPaneStyle={savePaneStyle}
          />
      </Suspense>
    )}
    {session && gitOpen && (
      <Suspense fallback={null}>
        <GitPanelDialog open onOpenChange={setGitOpen} folder={session.folder} workspace={session.name ?? session.project.name}
          onOpenWorktree={(tree) => openWorktreeWorkspace(tree.path, tree.branch)} onNewWorktree={newWorktreeWorkspace} />
      </Suspense>
    )}
    {closeTarget && (
      <Suspense fallback={null}>
        <CloseAgentDialog target={closeTarget} busy={busy} onCancel={() => setCloseRequest(null)} onConfirm={confirmClose} />
      </Suspense>
    )}

    <main className="min-h-0 flex-1">
      <IdeSidePanelFrame markInUse={paneStyle === "minimal"} appearance={appearance ?? undefined} onScreen={onScreen}>
      <div className="relative h-full min-h-0">
      {/* The thread over its terminal drawer. Both stay mounted in the grid
          too, so switching back to Chat restores scroll, timelines, and shells
          without remounting. */}
      <div className={cn("h-full min-h-0 flex-col", threads ? "flex" : "hidden")}>
        {threadsMounted && <div className="min-h-0 flex-1"><ThreadColumns onScreen={onScreen && threads && !editorShown} covered={panelCoversGrid} appearance={appearance ?? undefined} /></div>}
        {hasThreadShells && (
          <Suspense fallback={null}>
            <ThreadTerminalDrawer onScreen={onScreen && threads && !editorShown && !panelCoversGrid} />
          </Suspense>
        )}
      </div>
      {/* The grid stays mounted behind the threads once visited: its terminals
          keep running and come back exactly as they were when the layout switches back. */}
      <div hidden={threads} className="h-full min-h-0">
      {/* A workspace this window has not seen yet holds its place at once;
          the grid underneath stays mounted, hidden and parked, so the warm
          panes of the workspace being left survive the switch. */}
      {gridMounted && front && skeleton && <WorkspaceGridSkeleton workspaceId={front.id} name={front.name} panes={front.panes} />}
      {gridMounted && (gridSession ? (
        <div hidden={skeleton} className="h-full min-h-0">
          <Suspense fallback={null}>
            <RetainedWorkspaceGrid session={gridSession} onScreen={onScreen && !threads && !editorShown && !panelCoversGrid && !skeleton} workspaceIds={workspaceIds} onChanged={handleGridChanged}
              onAdd={openAgentPicker} onClose={closeAgent} onSelect={setSelected} selected={selected} fontSize={fontSize} appearance={appearance} disabled={busy}
              onMutationStart={beginGridMutation} onMutationEnd={endGridMutation} paneStyle={paneStyle} workspaces={workspaceList} />
          </Suspense>
        </div>
      ) : skeleton ? null : state === null ? (
        <div data-testid="agentic-ide-loading" className="flex h-full items-center justify-center gap-2 text-sm text-muted-foreground"><Loader2 className="h-4 w-4 animate-spin" />{t("ide_view.loading_projects")}</div>
      ) : <div className="flex h-full flex-col items-center justify-center gap-3 px-6 text-center">
        <FolderPlus className="h-8 w-8 text-muted-foreground/70" />
        <h1 className="text-lg font-medium">{projects.some((project) => !project.scratch && !project.archived) ? t("ide_view.choose_workspace") : t("ide_threads.connect_a_project")}</h1>
        <p className="max-w-md text-sm text-muted-foreground">{projects.some((project) => !project.scratch && !project.archived) ? t("ide_view.select_workspace_hint") : t("ide_view.connect_folder_hint")}</p>
        <button type="button" onClick={() => setProjectDialog(true)} className="mt-2 rounded-md border border-border px-3 py-1.5 text-sm hover:bg-accent">{t("ide_threads.connect_folder")}</button>
      </div>)}
      </div>
      <CodeEditorHost workspaceId={ideWorkspace?.id ?? null} workspacePath={ideWorkspace?.path ?? ""} stagedPane={stagedPane} />
      </div>
      </IdeSidePanelFrame>
    </main>

    {hotkeysEnabled && (
      <Suspense fallback={null}>
        <IdeHotkeyMenu enabled agents={hotkeyAgents} pane={session ? selected : ""} onAction={runHotkey}
          onRenamePane={(name) => sendPaneCommand({ kind: "rename", name })}
          onPassThrough={() => {
            if (!session || !selected) return;
            // The control code of the user's leader chord; a leader that is not
            // Ctrl+letter has none to pass through.
            const data = leaderPassthrough(appChord("ide_menu"));
            if (data === null) return;
            const detail: PaneInputDetail = { workspaceId: session.id, pane: selected, data };
            window.dispatchEvent(new CustomEvent(PANE_INPUT_EVENT, { detail }));
          }} />
      </Suspense>
    )}
    {voiceOpen && (
      <Suspense fallback={null}>
        <VoiceBubble open onClose={closeVoice} onScreen={onScreen} onJumpToPane={jumpToPane} promptTarget={selected} />
      </Suspense>
    )}

    {agentPicker && <div className="fixed inset-0 z-[80] flex items-center justify-center bg-background/75 p-4 backdrop-blur-sm"
      role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setAgentPicker(null); }}>
      <section data-ide-dialog tabIndex={-1} role="dialog" aria-modal="true" aria-label={t("ide_view.add_agent")}
        className="w-full max-w-lg rounded-2xl border border-border bg-card p-5 shadow-2xl">
        <div className="mb-4 flex items-center justify-between gap-3">
          <div><h2 className="text-base font-semibold">{t("ide_view.add_agent")}</h2><p className="mt-1 text-xs text-muted-foreground">{agentPicker.name}{session && <> · {fill(t(session.terminals.length === 1 ? "ide_view.agents_one" : "ide_view.agents_other"), { count: session.terminals.length })}</>}</p></div>
          <button type="button" aria-label={t("common.close")} onClick={() => setAgentPicker(null)} className="rounded-md p-1.5 hover:bg-muted"><X className="h-4 w-4" /></button>
        </div>

        <Suspense fallback={null}>
          {session && <div className="mb-4"><GitCheckoutPicker folder={session.folder} value={agentGit} onChange={setAgentGit} disabled={busy} context="agent" /></div>}
          <div className="mb-4"><RunOnPicker value={agentComputer} onChange={setAgentComputer} disabled={busy} hideWhenNone /></div>
        </Suspense>

        {session && session.terminals.length > 0 && agentGit.mode === "current" && (() => {
          const anchorTerminal = session.terminals.find((terminal) => terminal.name === splitAnchor);
          return <div className="mb-4 space-y-2.5 rounded-xl border border-border bg-muted/40 p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-medium text-foreground">{t("ide_view.where_open")}</span>
              <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
                <span>{t("ide_view.next_to")}</span>
                <BrandedSelect ariaLabel={t("ide_view.split_next_to")} value={splitAnchor} disabled={busy} onValueChange={setSplitAnchor}
                  className="h-7 w-auto min-w-[11rem] px-2 py-1 text-xs font-medium"
                  options={[
                    ...session.terminals.map((terminal) => ({ value: terminal.name, label: `${terminal.name} · ${terminal.display_name}` })),
                    { value: "", label: t("ide_view.auto_grid") },
                  ]} />
              </div>
            </div>
            {anchorTerminal ? <div className="grid grid-cols-4 gap-2" role="radiogroup" aria-label={t("ide_view.split_direction")}>
              {SPLIT_DIRECTIONS.map((item) => {
                const checked = effectiveDirection === item.id;
                return <button key={item.id} type="button" role="radio" aria-checked={checked} aria-label={t(`ide_view.split_${item.key}_aria`)}
                  disabled={busy} title={t(`ide_view.split_${item.key}_hint`)}
                  onClick={() => { setSplitDirection(item.id); storeSplitDirection(item.id); }}
                  className={cn("flex flex-col items-center justify-center gap-1.5 rounded-lg border py-2 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-40",
                    checked ? "border-primary bg-primary/10 text-foreground ring-1 ring-primary/40" : "border-border bg-background text-muted-foreground hover:bg-muted hover:text-foreground")}>
                  <item.Icon className="h-4 w-4" /><span>{t(`ide_view.split_${item.key}`)}</span>
                </button>;
              })}
            </div> : <p className="text-xs text-muted-foreground">{t("ide_view.joins_grid")}</p>}
          </div>;
        })()}

        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          {agentChoices.map((agent) => <button key={agent.name} type="button" disabled={busy}
            onClick={() => {
              const owner = agentPicker.id;
              // Copying a folder to a computer takes a while: the dialog stays
              // open, saying so, until the pane exists there.
              const close = () => setAgentPicker(null);
              if (!agentComputer) close();
              if (agentGit.mode !== "current") { addAgentInWorktree(agent.name, agentGit, agentComputer); if (agentComputer) close(); }
              else addAgent(agent.name, owner, effectiveDirection ? splitAnchor : undefined, effectiveDirection ?? "down", agentComputer, agentComputer ? close : undefined);
            }}
            className="flex min-h-12 items-center gap-3 rounded-lg border border-border px-3 py-2 text-left text-sm font-medium hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
            <AgentMark agent={agent.name} label={agent.display_name} logoUrl={agent.logo_url} variant="plain" />{agent.display_name}
          </button>)}
          {/* A command of the user's own, named and marked by them. Once saved
              it is listed here, in every pane menu, and by its name to voice
              ("open five Cursor terminals"). */}
          <button type="button" disabled={busy} data-testid="add-agent-custom-cli" onClick={() => setCustomCliOpen(true)}
            className="flex min-h-12 items-center gap-3 rounded-lg border border-dashed border-border px-3 py-2 text-left text-sm font-medium text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
            <Plus className="h-4 w-4" aria-hidden="true" />{t("custom_cli.add_button")}
          </button>
        </div>
        {busy && agentComputer && <p role="status" className="mt-3 flex items-center gap-2 text-xs text-muted-foreground">
          <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />{t("ide_view.copying_starting")}</p>}
        {agentChoices.length === 0 && <p className="text-sm text-muted-foreground">{t("ide_view.connect_agent_clis")}</p>}
      </section>
    </div>}

    {/* Outside the picker's backdrop on purpose: a portal still bubbles React
        events to its parent, and a click in this form must not read as a click
        on the backdrop that dismisses the picker. */}
    {customCliOpen && (
      <Suspense fallback={null}>
        <CustomCliDialog open onOpenChange={setCustomCliOpen}
          onSaved={() => void fetchIdeAgents(true).then((response) => setAgents(response.agents)).catch((error) => pushToast("error", (error as Error).message))} />
      </Suspense>
    )}

    {projectDialog && (
      <Suspense fallback={null}>
        <ProjectConnectDialog onClose={() => setProjectDialog(false)} onConnect={connect} />
      </Suspense>
    )}

    {workspaceProject && <div className="fixed inset-0 z-[80] flex items-center justify-center bg-background/75 p-4 backdrop-blur-sm" role="presentation" onMouseDown={(event) => { if (!busy && event.target === event.currentTarget) setWorkspaceProject(null); }}>
      <section data-ide-dialog tabIndex={-1} role="dialog" aria-modal="true" aria-label={t("ide_projects.new_workspace")} aria-busy={busy}
        className="flex max-h-[90vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-border bg-card shadow-2xl">
        <header className="shrink-0 px-6 pb-5 pt-6 sm:px-8 sm:pt-7">
          <div className="flex items-center justify-between gap-4">
            <h2 className="text-xl font-semibold tracking-tight">{t("ide_projects.new_workspace")}</h2>
            <button type="button" aria-label={t("common.close")} disabled={busy} onClick={() => setWorkspaceProject(null)}
              className="rounded-lg p-2 text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"><X className="h-5 w-5" /></button>
          </div>
          <p className="mt-1 truncate text-sm text-muted-foreground" title={workspaceProject.path}>
            <span className="text-foreground">{workspaceProject.name}</span><span className="mx-2 opacity-50">/</span>{workspaceProject.path}
          </p>
        </header>
        <div className="min-h-0 space-y-6 overflow-y-auto px-6 pb-6 sm:px-8">
          <label className="block text-xs font-medium text-muted-foreground">{t("ide_view.name_optional")}
            <input value={workspaceName} disabled={busy} onChange={(event) => setWorkspaceName(event.target.value)}
              placeholder={t("ide_view.workspace_placeholder")} className="mt-2 h-11 w-full rounded-lg border border-input bg-background/60 px-3 text-sm text-foreground outline-none focus:border-ring focus:ring-1 focus:ring-ring/30" />
          </label>
          <Suspense fallback={null}>
            <WorkspaceAgentSetup agents={workspaceChoices} sessions={workspaceAgents} onChange={setWorkspaceAgents} disabled={busy} />
            <GitCheckoutPicker folder={workspaceProject.path} value={workspaceGit} onChange={setWorkspaceGit} disabled={busy} context="workspace" />
            <RunOnPicker value={workspaceComputer} onChange={setWorkspaceComputer} disabled={busy} allowAuto />
          </Suspense>
        </div>
        <footer className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-t border-border bg-muted/20 px-6 py-4 sm:px-8">
          <span className="text-xs text-muted-foreground" aria-live="polite">{fill(t(workspaceAgents.length === 1 ? "ide_view.sessions_one" : "ide_view.sessions_other"), { count: workspaceAgents.length })} · {fill(t(new Set(workspaceAgents.filter(Boolean)).size === 1 ? "ide_view.agents_one" : "ide_view.agents_other"), { count: new Set(workspaceAgents.filter(Boolean)).size })}</span>
          <div className="flex gap-2">
            <button type="button" disabled={busy} onClick={() => setWorkspaceProject(null)} className="rounded-lg px-4 py-2.5 text-sm text-muted-foreground hover:bg-muted disabled:opacity-50">{t("common.cancel")}</button>
            <button type="button" disabled={busy || workspaceAgents.length === 0 || workspaceAgents.some((name) => !workspaceChoices.some((agent) => agent.name === name))}
              onClick={createWorkspace} className="rounded-lg bg-primary px-4 py-2.5 text-sm font-medium text-primary-foreground disabled:opacity-50">{busy ? (workspaceComputer ? t("ide_view.copying_folder") : t("ide_view.starting")) : t("ide_projects.create_workspace")}</button>
          </div>
        </footer>
      </section>
    </div>}
    {renameOpen && <div className="fixed inset-0 z-[80] flex items-center justify-center bg-background/75 p-4 backdrop-blur-sm" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setRenameOpen(false); }}>
      <form data-ide-dialog tabIndex={-1} role="dialog" aria-modal="true" aria-label={t("ide_projects.rename_workspace")} onSubmit={(event) => { event.preventDefault(); saveWorkspaceName(); }} className="w-full max-w-sm rounded-xl border border-border bg-card p-5 shadow-2xl">
        <h2 className="mb-4 text-sm font-semibold">{t("ide_projects.rename_workspace")}</h2>
        <label className="block text-xs text-muted-foreground">{t("ide_view.workspace_name")}<input autoFocus value={renameValue} onChange={(event) => setRenameValue(event.target.value)} className="mt-1 w-full rounded-md border border-input bg-background px-3 py-2 text-sm text-foreground" /></label>
        <div className="mt-4 flex justify-end gap-2"><button type="button" onClick={() => setRenameOpen(false)} className="rounded-md px-3 py-1.5 text-sm text-muted-foreground hover:bg-accent">{t("common.cancel")}</button><button type="submit" disabled={busy || !renameValue.trim()} className="rounded-md bg-primary px-3 py-1.5 text-sm text-primary-foreground disabled:opacity-50">{t("common.save")}</button></div>
      </form>
    </div>}
  </div>;
}
