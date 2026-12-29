/**
 * What another program may do to this window: open one thing in it, or arrange
 * it (`POST /api/ui/open` and `/api/ui/layout`, dodaios/ui/web/ui_command_routes.py).
 *
 * Each entry is the call the matching click makes. The types come from the
 * backend's models, so a field or value added there does not compile here until
 * it does something.
 */
import {
  openCodingThread,
  showCodingGrid,
  showCodingThreads,
} from "@/components/agentic/threads/openCodingThread";
import { foldInSidebar } from "@/components/agentic/threads/sidebarFold";
import type { UiLayoutContract, UiOpenContract } from "@/schema/generated";
import { invalidateAgentChatSessions } from "@/lib/agentChatApi";
import { IDE_SECTIONS } from "@/lib/ideSections";
import { useAppZoomSettings } from "@/store/appZoomSettings";
import { useAssistantPanelStore } from "@/store/assistantPanel";
import { useEventStore } from "@/store/events";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useNavSidebarStore } from "@/store/navSidebar";
import { useSettingsJump } from "@/store/settingsJump";
import { chatSideFile, useSideFileStore } from "@/store/sideFile";
import { drawerShown, useThreadTerminalsStore } from "@/store/threadTerminals";
import { useThreadOverviewStore } from "@/store/threadOverview";
import { useTilingStore } from "@/store/tiling";

/** One handler per field; a field that was not sent stays as it is. */
type Handlers<T> = { [K in keyof Required<T>]: (value: NonNullable<T[K]>) => void };

function showIde(): void {
  const { activeSection, setActiveSection } = useEventStore.getState();
  if (!IDE_SECTIONS.includes(activeSection)) setActiveSection("agentic-ide");
}

const OPEN: Handlers<Omit<UiOpenContract, "beside">> = {
  // The route sends a page or a chat this way only to put it beside the open one;
  // in the plain case it sends `NavigateSidebar`.
  page: (page) => useTilingStore.getState().openBeside(page),
  chat: (sessionId) => {
    const threads = useIdeThreadsStore.getState();
    invalidateAgentChatSessions();
    // With nothing open there is no column to stand beside.
    if (!threads.selection.sessionId && !threads.selection.team) {
      openCodingThread(sessionId);
      return;
    }
    threads.placeColumn({ sessionId, projectId: threads.projectOf[sessionId] ?? "" }, threads.split.length + 1);
    showCodingThreads();
  },
  workspace: (workspaceId) => {
    showCodingGrid();
    useIdeProjectsStore.getState().activateWorkspace(workspaceId);
  },
  settings: (group) => {
    useSettingsJump.getState().request(group);
    useEventStore.getState().setActiveSection("settings");
  },
  file: (path) => {
    showIde();
    useSideFileStore.getState().show(chatSideFile(path, ""));
  },
  new_chat_in: (projectId) => {
    useIdeThreadsStore.getState().newThread(projectId);
    showCodingThreads();
  },
};

const LAYOUT: Handlers<UiLayoutContract> = {
  sidebar: (value) => {
    const sidebar = useNavSidebarStore.getState();
    if (value === "shown") sidebar.expand();
    else sidebar.setCollapsed(true);
  },
  fold: (ids) => ids.forEach((id) => foldInSidebar(id, false)),
  unfold: (ids) => ids.forEach((id) => foldInSidebar(id, true)),
  side_panel: (tab) => {
    const panel = useIdeSidePanelStore.getState();
    if (tab === "closed") {
      panel.setOpen(false);
      return;
    }
    showIde();
    panel.openTab(tab);
  },
  side_panel_size: (size) => useIdeSidePanelStore.getState().setMaximized(size === "full"),
  ide_view: (view) => (view === "grid" ? showCodingGrid() : showCodingThreads()),
  terminal_drawer: (value) => {
    const drawer = useThreadTerminalsStore.getState();
    if (drawerShown(drawer) !== (value === "shown")) drawer.toggle();
  },
  thread_overview: (value) => useThreadOverviewStore.getState().setHidden(value === "hidden"),
  assistant_panel: (value) => useAssistantPanelStore.getState().setOpen(value === "shown"),
  pages: (preset) => useTilingStore.getState().applyPreset(preset),
  zoom_percent: (percent) => useAppZoomSettings.getState().setLevel(percent / 100),
};

function run<T extends object>(handlers: Handlers<T>, args: T): void {
  for (const key of Object.keys(handlers) as (keyof T)[]) {
    const value = args[key];
    if (value !== undefined && value !== null) handlers[key](value as NonNullable<T[typeof key]>);
  }
}

/** Carry out one `UiCommand` event. */
export function runUiCommand(payload: { kind?: unknown; args?: unknown }): void {
  // A detached window shows one page and has nothing around it to arrange.
  if (useEventStore.getState().solo) return;
  if (!payload.args || typeof payload.args !== "object") return;
  if (payload.kind === "open") run(OPEN, payload.args as UiOpenContract);
  else if (payload.kind === "layout") run(LAYOUT, payload.args as UiLayoutContract);
}
