import { beforeEach, describe, expect, it, vi } from "vitest";
import { SIDEBAR_FOLD_EVENT } from "@/components/agentic/threads/sidebarFold";
import { leaves } from "@/lib/tilingLayout";
import { runUiCommand } from "@/lib/uiCommands";
import { useAppZoomSettings } from "@/store/appZoomSettings";
import { useAssistantPanelStore } from "@/store/assistantPanel";
import { useEventStore } from "@/store/events";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useNavSidebarStore } from "@/store/navSidebar";
import { useSettingsJump } from "@/store/settingsJump";
import { useSideFileStore } from "@/store/sideFile";
import { drawerShown, useThreadTerminalsStore } from "@/store/threadTerminals";
import { useThreadOverviewStore } from "@/store/threadOverview";
import { useTilingStore } from "@/store/tiling";

const open = (args: object) => runUiCommand({ kind: "open", args });
const layout = (args: object) => runUiCommand({ kind: "layout", args });
const section = () => useEventStore.getState().activeSection;

describe("runUiCommand", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}")));
    localStorage.clear();
    useEventStore.setState({ solo: false, activeSection: "chats" });
    useTilingStore.getState().applyPreset("single");
    useIdeSidePanelStore.setState({ open: false, tabs: [], layout: null, focusedPane: null, maximized: false });
    useIdeThreadsStore.setState({ layout: "threads", selection: { projectId: "p1", sessionId: "main" }, split: [], mainAt: 0, projectOf: { side: "p2" } });
    useThreadTerminalsStore.setState({ folder: "/work", open: false, shells: [], active: {} });
  });

  it("folds and shows the sidebar, and asking twice changes nothing", () => {
    layout({ sidebar: "hidden" });
    layout({ sidebar: "hidden" });
    expect(useNavSidebarStore.getState().collapsed).toBe(true);
    layout({ sidebar: "shown" });
    expect(useNavSidebarStore.getState().collapsed).toBe(false);
  });

  it("folds and opens projects and chat groups in the sidebar", () => {
    const heard: unknown[] = [];
    const listen = (event: Event) => heard.push((event as CustomEvent).detail);
    window.addEventListener(SIDEBAR_FOLD_EVENT, listen);
    layout({ fold: ["p1", "g1"], unfold: ["p2"] });
    window.removeEventListener(SIDEBAR_FOLD_EVENT, listen);
    expect(heard).toEqual([{ id: "p1", open: false }, { id: "g1", open: false }, { id: "p2", open: true }]);
  });

  it("opens the side panel on a tab in the coding view, covers it, and closes it", () => {
    layout({ side_panel: "changes", side_panel_size: "full" });
    expect(section()).toBe("agentic-ide");
    expect(useIdeSidePanelStore.getState()).toMatchObject({ open: true, active: "changes", maximized: true });
    layout({ side_panel: "closed" });
    expect(useIdeSidePanelStore.getState()).toMatchObject({ open: false, maximized: false });
  });

  it("switches between the chat and the terminal grid", () => {
    layout({ ide_view: "grid" });
    expect([section(), useIdeThreadsStore.getState().layout]).toEqual(["agentic-ide-classic", "grid"]);
    layout({ ide_view: "chat" });
    expect([section(), useIdeThreadsStore.getState().layout]).toEqual(["agentic-ide", "threads"]);
  });

  it("pulls the terminal drawer up once and puts it down", () => {
    layout({ terminal_drawer: "shown" });
    layout({ terminal_drawer: "shown" });
    expect(drawerShown(useThreadTerminalsStore.getState())).toBe(true);
    expect(useThreadTerminalsStore.getState().shells).toHaveLength(1);
    layout({ terminal_drawer: "hidden" });
    expect(drawerShown(useThreadTerminalsStore.getState())).toBe(false);
  });

  it("sets the overview card, the assistant's panel and the zoom", () => {
    layout({ thread_overview: "hidden", assistant_panel: "hidden", zoom_percent: 125 });
    expect(useThreadOverviewStore.getState().hidden).toBe(true);
    expect(useAssistantPanelStore.getState().open).toBe(false);
    expect(useAppZoomSettings.getState().level).toBe(1.25);
    layout({ thread_overview: "shown", assistant_panel: "shown" });
    expect(useThreadOverviewStore.getState().hidden).toBe(false);
    expect(useAssistantPanelStore.getState().open).toBe(true);
  });

  it("puts a page beside the open one and goes back to one page", () => {
    open({ page: "memory", beside: true });
    expect(leaves(useTilingStore.getState().tree).map((tile) => tile.section)).toEqual(["chats", "memory"]);
    layout({ pages: "single" });
    expect(useTilingStore.getState().tree).toBeNull();
  });

  it("puts a coding chat in a column beside the open one, once", () => {
    open({ chat: "side", beside: true });
    open({ chat: "side", beside: true });
    expect(useIdeThreadsStore.getState().split).toEqual([{ sessionId: "side", projectId: "p2" }]);
    expect(useIdeThreadsStore.getState().selection.sessionId).toBe("main");
    expect(section()).toBe("agentic-ide");
  });

  it("opens the chat itself when there is none to stand beside", () => {
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: null } });
    open({ chat: "side", beside: true });
    expect(useIdeThreadsStore.getState().selection.sessionId).toBe("side");
    expect(useIdeThreadsStore.getState().split).toEqual([]);
  });

  it("opens a file, a settings group, a workspace and an empty chat", () => {
    open({ file: "/work/notes.md" });
    expect(useSideFileStore.getState().file?.path).toBe("/work/notes.md");
    expect(useIdeSidePanelStore.getState()).toMatchObject({ open: true, active: "file" });

    open({ settings: "wake-word" });
    expect([section(), useSettingsJump.getState().take()]).toEqual(["settings", "wake-word"]);

    open({ workspace: "w1" });
    expect(useIdeProjectsStore.getState().action).toMatchObject({ kind: "activate-workspace", workspaceId: "w1" });

    open({ new_chat_in: "p3" });
    expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p3", sessionId: null });
    expect(useIdeThreadsStore.getState().layout).toBe("threads");
  });

  it("does nothing in a detached window or for an event it does not know", () => {
    useNavSidebarStore.getState().setCollapsed(false);
    useEventStore.setState({ solo: true });
    layout({ sidebar: "hidden" });
    useEventStore.setState({ solo: false });
    runUiCommand({ kind: "other", args: { sidebar: "hidden" } });
    runUiCommand({ kind: "layout" });
    expect(useNavSidebarStore.getState().collapsed).toBe(false);
  });
});
