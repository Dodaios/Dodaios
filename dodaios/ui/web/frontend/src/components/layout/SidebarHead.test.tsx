import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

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

it("renders the streamlined unified sidebar order: New, Search, Voice, Nodes, Plugins, Dodaios", () => {
  render(<SidebarHead />);
  const order = [
    "sidebar-new-chat",
    "sidebar-search",
    "sidebar-shortcut-dictation",
    "sidebar-shortcut-visualization",
    "sidebar-shortcut-plugins",
    "sidebar-assistant",
  ].map((id) => screen.getByTestId(id));

  for (let i = 0; i < order.length - 1; i++) {
    expect(order[i].compareDocumentPosition(order[i + 1]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  }

  fireEvent.click(screen.getByTestId("sidebar-search"));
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

it("switches between Threads and Grid via the top mode pill", () => {
  useIdeThreadsStore.setState({ layout: "threads" });
  render(<SidebarHead />);

  const threadsBtn = screen.getByTestId("sidebar-mode-threads");
  const gridBtn = screen.getByTestId("sidebar-mode-grid");
  expect(threadsBtn.getAttribute("aria-pressed")).toBe("true");
  expect(gridBtn.getAttribute("aria-pressed")).toBe("false");

  fireEvent.click(gridBtn);
  expect(useIdeThreadsStore.getState().layout).toBe("grid");
  expect(useEventStore.getState().activeSection).toBe("agentic-ide");

  fireEvent.click(threadsBtn);
  expect(useIdeThreadsStore.getState().layout).toBe("threads");
  expect(useEventStore.getState().activeSection).toBe("agentic-ide");
});
