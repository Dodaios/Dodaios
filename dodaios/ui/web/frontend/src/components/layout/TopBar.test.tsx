import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

let TopBar: typeof import("./TopBar").TopBar;
let useEventStore: typeof import("@/store/events").useEventStore;
let useAssistantPanelStore: typeof import("@/store/assistantPanel").useAssistantPanelStore;
let useHomeStore: typeof import("@/store/home").useHomeStore;
let resetSectionHistory: typeof import("@/hooks/useSectionHistory").resetSectionHistory;
let useIdeSidePanelStore: typeof import("@/store/ideSidePanel").useIdeSidePanelStore;
let useIdeThreadsStore: typeof import("@/store/ideThreads").useIdeThreadsStore;
let useThreadTerminalsStore: typeof import("@/store/threadTerminals").useThreadTerminalsStore;
let useWorkspacePanesStore: typeof import("@/store/workspacePanes").useWorkspacePanesStore;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/hooks/useUpdate", () => ({
    useUpdate: () => ({ status: { managed: false, update_available: false } }),
  }));
  // The caption's Dodaios switch draws the voice dot; useVoiceMode would fetch.
  vi.doMock("@/hooks/useVoiceMode", () => ({
    useVoiceMode: () => ({ connecting: false }),
  }));
  vi.doMock("@/components/MascotGigi", () => ({
    MascotGigi: () => <div data-testid="mascot-gigi" />,
  }));
  ({ TopBar } = await import("./TopBar"));
  ({ useEventStore } = await import("@/store/events"));
  ({ useAssistantPanelStore } = await import("@/store/assistantPanel"));
  ({ useHomeStore } = await import("@/store/home"));
  ({ resetSectionHistory } = await import("@/hooks/useSectionHistory"));
  ({ useIdeSidePanelStore } = await import("@/store/ideSidePanel"));
  ({ useIdeThreadsStore } = await import("@/store/ideThreads"));
  ({ useThreadTerminalsStore } = await import("@/store/threadTerminals"));
  ({ useWorkspacePanesStore } = await import("@/store/workspacePanes"));
});

afterAll(() => {
  vi.doUnmock("@/hooks/useUpdate");
  vi.doUnmock("@/hooks/useVoiceMode");
  vi.doUnmock("@/components/MascotGigi");
  vi.resetModules();
});

// The caption is on every screen. Tests still name the section so a later
// change cannot quietly drop back/forward on one of them.
beforeEach(() => {
  useEventStore.setState({
    activeSection: "dictation",
    solo: false,
  });
  // The shut side panel's toggle counts waiting agents; no poll leaves the test.
  useWorkspacePanesStore.setState({ panes: [], load: async () => {} });
});
afterEach(() => {
  cleanup();
  delete (window as unknown as { pywebview?: unknown }).pywebview;
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("TopBar caption buttons", () => {
  it("offers the layout menu without theme or restart controls", () => {
    useEventStore.setState({ activeSection: "agents" });
    render(<TopBar />);
    expect(screen.queryByTestId("theme-toggle")).toBeNull();
    expect(screen.getByTestId("layout-menu-button")).toBeTruthy();
    expect(screen.queryByTestId("section-nav-sidebar")).toBeNull();
    expect(screen.queryByRole("button", { name: /restart/i })).toBeNull();
  });
});

describe("TopBar side panel toggle", () => {
  it("opens and closes the IDE side panel from the caption", () => {
    useEventStore.setState({ activeSection: "agentic-ide" });
    useIdeSidePanelStore.setState({ open: false, maximized: false });
    render(<TopBar />);
    fireEvent.click(screen.getByTestId("ide-side-panel-toggle"));
    expect(useIdeSidePanelStore.getState().open).toBe(true);
    fireEvent.click(screen.getByTestId("ide-side-panel-toggle"));
    expect(useIdeSidePanelStore.getState().open).toBe(false);
  });

  it("stays out of every other section", () => {
    render(<TopBar />);
    expect(screen.queryByTestId("ide-side-panel-toggle")).toBeNull();
    expect(screen.queryByTestId("thread-terminal-toggle")).toBeNull();
  });
});

describe("TopBar terminal drawer toggle", () => {
  beforeEach(() => {
    useEventStore.setState({ activeSection: "agentic-ide" });
    useIdeSidePanelStore.setState({ open: false, maximized: false });
    useThreadTerminalsStore.setState({ folder: "/code/app", open: false, shells: [], active: {} });
  });
  afterEach(() => useIdeThreadsStore.setState({ layout: "grid" }));

  it("sits before the side panel toggle in the thread layout and starts a shell", () => {
    useIdeThreadsStore.setState({ layout: "threads" });
    render(<TopBar />);
    const terminal = screen.getByTestId("thread-terminal-toggle");
    const panel = screen.getByTestId("ide-side-panel-toggle");
    expect(terminal.compareDocumentPosition(panel) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.click(terminal);
    expect(useThreadTerminalsStore.getState()).toMatchObject({ open: true });
    expect(useThreadTerminalsStore.getState().shells).toHaveLength(1);
  });

  it("is not offered in the terminal grid", () => {
    useIdeThreadsStore.setState({ layout: "grid" });
    render(<TopBar />);
    expect(screen.queryByTestId("thread-terminal-toggle")).toBeNull();
    expect(screen.getByTestId("ide-side-panel-toggle")).toBeTruthy();
  });

  it("steps aside while a maximized side panel covers the thread", () => {
    useIdeThreadsStore.setState({ layout: "threads" });
    useIdeSidePanelStore.setState({ open: true, maximized: true });
    render(<TopBar />);
    expect(screen.queryByTestId("thread-terminal-toggle")).toBeNull();
  });
});

describe("TopBar section navigation", () => {
  beforeEach(() => {
    resetSectionHistory();
    useEventStore.setState({ activeSection: "chats", solo: false });
  });

  it.each(["chats", "agents", "dictation", "visualization", "profile"] as const)(
    "shows back/forward in the caption on %s",
    (section) => {
      useEventStore.setState({ activeSection: section });
      render(<TopBar />);
      expect(screen.getByTestId("section-nav-buttons")).toBeTruthy();
      expect(screen.getByTestId("section-nav-back")).toBeTruthy();
      expect(screen.getByTestId("section-nav-forward")).toBeTruthy();
      cleanup();
    },
  );

  it("stays out of a solo tool window", () => {
    useEventStore.setState({ solo: true });
    render(<TopBar />);
    expect(screen.queryByTestId("section-nav-buttons")).toBeNull();
  });
});

describe("TopBar caption on every section", () => {
  it.each([false, true])("leaves native macOS controls to Cocoa (solo=%s)", async (solo) => {
    useEventStore.setState({ solo });
    (window as unknown as { pywebview?: { api: object } }).pywebview = { api: {} };
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ ok: true, frameless: false, controls: "none", platform: "darwin" }),
    });
    vi.stubGlobal("fetch", fetchMock);

    try {
      await act(async () => { render(<TopBar />); });
      expect(fetchMock).toHaveBeenCalledWith("/api/window/chrome");
      expect(screen.queryByTestId("window-controls")).toBeNull();
      fireEvent.doubleClick(screen.getByTestId("window-caption").querySelector(".pywebview-drag-region")!);
      expect(fetchMock.mock.calls.some(([url]) => url === "/api/window/command")).toBe(false);
    } finally {
      delete (window as unknown as { pywebview?: unknown }).pywebview;
    }
  });

  it.each(["chats", "agents", "agentic-ide-classic", "dictation"] as const)(
    "renders the caption on %s",
    (section) => {
      useEventStore.setState({ activeSection: section });
      render(<TopBar />);
      const caption = screen.getByTestId("window-caption");
      expect(caption.className).not.toContain("jarvis-shell-surface");
      expect(caption).toBeTruthy();
      expect(screen.queryByTestId("window-close")).toBeNull();
    },
  );

  it("keeps the window buttons at the right end of the caption", async () => {
    (window as unknown as { pywebview?: { api: object } }).pywebview = { api: {} };
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({ ok: true, frameless: true, controls: "trailing", platform: "windows" }),
      }),
    );

    try {
      render(<TopBar />);

      const minimize = await screen.findByTestId("window-minimize");
      expect(minimize.compareDocumentPosition(screen.getByTestId("window-close")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    } finally {
      delete (window as unknown as { pywebview?: unknown }).pywebview;
    }
  });
});

describe("TopBar carries no place switch", () => {
  afterEach(() => {
    cleanup();
    useEventStore.setState({ activeSection: "chats", solo: false });
  });

  it("offers no Dodaios / IDE switch on any section: the sidebar picks what the main area shows", () => {
    for (const section of ["chats", "agentic-ide", "dictation"] as const) {
      useEventStore.setState({ activeSection: section });
      render(<TopBar />);
      expect(screen.queryByTestId("surface-switch")).toBeNull();
      expect(screen.queryByTestId("surface-dodaios")).toBeNull();
      expect(screen.queryByTestId("surface-ide")).toBeNull();
      expect(screen.queryByTestId("ide-layout-switch")).toBeNull();
      cleanup();
    }
  });
});

describe("TopBar assistant panel toggle", () => {
  beforeEach(() => {
    useEventStore.setState({ activeSection: "chats", solo: false });
    useHomeStore.setState({ agentChatId: null });
    useAssistantPanelStore.setState({ open: true });
  });
  afterEach(() => {
    cleanup();
    useAssistantPanelStore.setState({ open: true });
    useHomeStore.setState({ agentChatId: null });
  });

  it("shuts and opens the assistant's panel from the caption, where the thread's side panel has its button", () => {
    render(<TopBar />);
    const toggle = screen.getByTestId("assistant-panel-toggle");
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    fireEvent.click(toggle);
    expect(useAssistantPanelStore.getState().open).toBe(false);
    expect(screen.getByTestId("assistant-panel-toggle").getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(screen.getByTestId("assistant-panel-toggle"));
    expect(useAssistantPanelStore.getState().open).toBe(true);
    // The coding thread's toggles belong to the coding thread.
    expect(screen.queryByTestId("ide-side-panel-toggle")).toBeNull();
  });

  it("gives its place to the thread's toggles over a coding thread, and stands on no other page", () => {
    useEventStore.setState({ activeSection: "agentic-ide" });
    render(<TopBar />);
    expect(screen.queryByTestId("assistant-panel-toggle")).toBeNull();
    expect(screen.getByTestId("ide-side-panel-toggle")).toBeTruthy();
    cleanup();
    useEventStore.setState({ activeSection: "visualization" });
    render(<TopBar />);
    expect(screen.queryByTestId("assistant-panel-toggle")).toBeNull();
    expect(screen.queryByTestId("ide-side-panel-toggle")).toBeNull();
  });

  it("is not offered beside an agent's own chat, which has no panel", () => {
    useHomeStore.setState({ agentChatId: "agent-1" });
    render(<TopBar />);
    expect(screen.queryByTestId("assistant-panel-toggle")).toBeNull();
  });
});
