import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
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
import { useThreadChatStore } from "@/components/agentic/threads/threadModel";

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
  useThreadChatStore.setState({ sessions: [] });
  useQuickSwitchSettings.setState({ enabled: true });
  useQuickSwitcher.setState({ open: false });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it("renders the streamlined unified sidebar order: Dodaios at top, then New, Search, Voice, Nodes, Code Review, Plugins", () => {
  render(<SidebarHead />);
  const order = [
    "sidebar-assistant",
    "sidebar-canopy",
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

it("falls back to the in-app player only after a click when popups are blocked", async () => {
  const popup = vi.spyOn(window, "open").mockReturnValue(null);
  const request = vi.fn().mockResolvedValue(Response.json({ app: "dodaios-canopy", installed: true, version: "1.0.0" }));
  vi.stubGlobal("fetch", request);
  render(<SidebarHead />);
  const button = screen.getByRole("button", { name: "Canopy" });
  expect(button.closest('[data-testid="sidebar-assistant"]')).toBeNull();
  fireEvent.mouseEnter(button);
  fireEvent.focus(button);
  expect(request).not.toHaveBeenCalled();
  expect(document.querySelector("iframe")).toBeNull();

  fireEvent.click(button);
  expect(popup).toHaveBeenCalledTimes(1);
  const dialog = await screen.findByRole("dialog", { name: "Canopy" });
  expect(await screen.findByTitle("Canopy")).toBe(dialog.querySelector("iframe"));
  expect(request).toHaveBeenCalledTimes(1);
  expect(button.getAttribute("aria-expanded")).toBe("true");
  fireEvent.click(screen.getByTestId("canopy-dialog-close"));
  expect(button.getAttribute("aria-expanded")).toBe("false");
  expect(document.querySelector("iframe")).toBeNull();
  expect(useEventStore.getState().activeSection).toBe("visualization");
});

it("asks which project a new chat starts in, never taking the one in view", () => {
  useIdeProjectsStore.setState({ projects: [project("p1", { last_opened_at: 1 }), project("p2", { last_opened_at: 2 })] });
  useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
  render(<SidebarHead />);
  fireEvent.click(screen.getByTestId("sidebar-new-chat"));
  // Nothing started yet: the person picks.
  expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p1", sessionId: "s1" });
  const picker = screen.getByRole("dialog", { name: "Start in which project?" });
  // The most recently opened project leads.
  expect(within(picker).getAllByRole("menuitem").map((row) => row.textContent)).toEqual(["p2", "p1", "Connect folder"]);
  fireEvent.click(within(picker).getByRole("menuitem", { name: "p1" }));
  expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "p1", sessionId: null });
  expect(useIdeThreadsStore.getState().layout).toBe("threads");
  expect(useEventStore.getState().activeSection).toBe("agentic-ide");
  expect(screen.queryByRole("dialog", { name: "Start in which project?" })).toBeNull();
});

it("puts the project last worked in first, by its newest thread", () => {
  useIdeProjectsStore.setState({ projects: [project("main", { last_opened_at: 1 }), project("marketing", { last_opened_at: 2 })] });
  useThreadChatStore.setState({ sessions: [{ session_id: "t1", cwd: "/work/main", updated_ms: 5_000, last_message_ms: 5_000 }] as never });
  render(<SidebarHead />);
  fireEvent.click(screen.getByTestId("sidebar-new-chat"));
  const picker = screen.getByRole("dialog", { name: "Start in which project?" });
  expect(within(picker).getAllByRole("menuitem").map((row) => row.textContent)).toEqual(["main", "marketing", "Connect folder"]);
});

it("takes the top project on Enter, after a filter", () => {
  useIdeProjectsStore.setState({ projects: [project("Personal Jarvis", { last_opened_at: 1 }), project("Product Hunt", { last_opened_at: 2 })] });
  render(<SidebarHead />);
  fireEvent.click(screen.getByTestId("sidebar-new-chat"));
  const search = screen.getByTestId("new-chat-project-search");
  fireEvent.change(search, { target: { value: "jarvis" } });
  fireEvent.submit(search.closest("form")!);
  expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "Personal Jarvis", sessionId: null });
});

it("starts at once when there is only one project", () => {
  useIdeProjectsStore.setState({ projects: [project("p1"), project("old", { archived: true })] });
  render(<SidebarHead />);
  fireEvent.click(screen.getByTestId("sidebar-new-chat"));
  expect(screen.queryByRole("dialog")).toBeNull();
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
