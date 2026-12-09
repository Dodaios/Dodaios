import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, expect, it, vi } from "vitest";

import { SidebarHead } from "@/components/layout/SidebarHead";
import type { IdeProject } from "@/lib/agenticIdeApi";
import { useAgentChatStore } from "@/store/agentChat";
import { useEventStore } from "@/store/events";
import { useHomeStore } from "@/store/home";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useQuickSwitcher } from "@/store/quickSwitcher";
import { useQuickSwitchSettings } from "@/store/quickSwitchSettings";
import { useThreadSearchStore } from "@/store/threadSearch";

vi.mock("@/hooks/useVoiceMode", () => ({
  useVoiceMode: () => ({ activeProvider: null, activeProviderLabel: null, activeModel: null, sessionActive: false, activeSessionProvider: "", activeSessionModel: "" }),
}));

const project = (id: string, more: Partial<IdeProject> = {}) => ({ id, path: `/work/${id}`, name: id, color: null, pinned: false, archived: false, scratch: false,
  created_at: 0, last_opened_at: 0, exists: true, chats: 0, workspaces: [], ...more }) as unknown as IdeProject;

// The menu is its own chunk; fetching it once here keeps its first load out of a test's time limit.
beforeAll(async () => { await import("@/components/layout/SidebarMenu"); });
beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  useEventStore.setState({ activeSection: "visualization", assistantName: "George", connected: true, voiceReady: true, voiceState: "idle" });
  useHomeStore.setState({ agentChatId: null });
  useAgentChatStore.setState({ activeSessionId: "lead", opening: false });
  useIdeProjectsStore.setState({ projects: [project("p1"), project("p2", { pinned: true })], action: null });
  useIdeThreadsStore.setState({ layout: "grid", selection: { projectId: "", sessionId: null } });
  useThreadSearchStore.setState({ open: false });
  useQuickSwitchSettings.setState({ enabled: true });
  useQuickSwitcher.setState({ open: false });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const openMenu = async () => {
  fireEvent.click(screen.getByTestId("sidebar-title"));
  return screen.findByTestId("sidebar-menu");
};

it("leads the list with two rows alone: a new chat, then the assistant, the same height", () => {
  render(<SidebarHead />);
  const rows = ["sidebar-new-chat", "sidebar-assistant"].map((id) => screen.getByTestId(id));
  expect(rows[0].compareDocumentPosition(rows[1]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(rows.map((row) => row.textContent)).toEqual(["New chat", "George"]);
  for (const row of rows) expect(row.className).toContain("h-[30px]");
  // What one starts now and then is behind the title, not a row of its own.
  expect(screen.queryByText("New team thread")).toBeNull();
  expect(screen.queryByText("Dodaios Live")).toBeNull();
  // Search is one small icon: it says its name without printing it.
  const search = screen.getByRole("button", { name: "Search" });
  expect(search.textContent).toBe("");
  fireEvent.click(search);
  expect(useThreadSearchStore.getState().open).toBe(true);
});

it("starts a new chat from any page, in the pinned project when none is in view", () => {
  render(<SidebarHead />);
  fireEvent.click(screen.getByTestId("sidebar-new-chat"));
  expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p2", sessionId: null });
  expect(useIdeThreadsStore.getState().layout).toBe("threads");
  expect(useEventStore.getState().activeSection).toBe("agentic-ide");

  // The project in view wins over the pinned one.
  act(() => useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } }));
  fireEvent.click(screen.getByTestId("sidebar-new-chat"));
  expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p1", sessionId: null });
});

it("asks for a folder first when there is no project to start in", () => {
  useIdeProjectsStore.setState({ projects: [project("old", { archived: true })] });
  render(<SidebarHead />);
  fireEvent.click(screen.getByTestId("sidebar-new-chat"));
  expect(useIdeProjectsStore.getState().action?.kind).toBe("connect-project");
  expect(useEventStore.getState().activeSection).toBe("agentic-ide");
});

it("switches between Chat and Grid via the top-left title dropdown", async () => {
  useIdeThreadsStore.setState({ layout: "threads" });
  render(<SidebarHead />);
  expect(screen.getByTestId("sidebar-title").textContent).toBe("Chat");

  const menu = await openMenu();
  const chatOption = within(menu).getByTestId("sidebar-mode-threads");
  const gridOption = within(menu).getByTestId("sidebar-mode-grid");
  expect(chatOption.getAttribute("aria-checked")).toBe("true");
  expect(gridOption.getAttribute("aria-checked")).toBe("false");

  fireEvent.click(gridOption);
  expect(useIdeThreadsStore.getState().layout).toBe("grid");
  expect(useEventStore.getState().activeSection).toBe("agentic-ide-classic");
  expect(screen.queryByTestId("sidebar-menu")).toBeNull();
  expect(screen.getByTestId("sidebar-title").textContent).toBe("Grid");

  const menuAgain = await openMenu();
  expect(within(menuAgain).getByTestId("sidebar-mode-grid").getAttribute("aria-checked")).toBe("true");
  fireEvent.click(within(menuAgain).getByTestId("sidebar-mode-threads"));
  expect(useIdeThreadsStore.getState().layout).toBe("threads");
  expect(useEventStore.getState().activeSection).toBe("agentic-ide");
  expect(screen.getByTestId("sidebar-title").textContent).toBe("Chat");
});
