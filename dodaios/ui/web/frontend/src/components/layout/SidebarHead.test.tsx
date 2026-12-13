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

it("renders the streamlined unified sidebar order: Dodaios at top, then New, Search, Voice, Nodes, Code Review, Plugins", () => {
  render(<SidebarHead />);
  const order = [
    "sidebar-assistant",
    "sidebar-new-chat",
    "sidebar-search",
    "sidebar-shortcut-dictation",
    "sidebar-shortcut-visualization",
    "sidebar-shortcut-code-review",
    "sidebar-shortcut-plugins",
  ].map((id) => screen.getByTestId(id));

  for (let i = 0; i < order.length - 1; i++) {
    expect(order[i].compareDocumentPosition(order[i + 1]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  }

  fireEvent.click(screen.getByTestId("sidebar-shortcut-code-review"));
  expect(useEventStore.getState().activeSection).toBe("code-review");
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

it("leaves the Chat / Grid mode switch to TopBar instead of duplicating it in the sidebar", () => {
  render(<SidebarHead />);
  expect(screen.queryByTestId("sidebar-mode-pill")).toBeNull();
});
