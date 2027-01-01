import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TopBar } from "./TopBar";
import { useEventStore } from "@/store/events";
import { useAssistantPanelStore } from "@/store/assistantPanel";
import { useHomeStore } from "@/store/home";
import { resetViewHistory } from "@/store/viewHistory";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useThreadTerminalsStore } from "@/store/threadTerminals";
import { useWorkspacePanesStore } from "@/store/workspacePanes";

vi.mock("@/hooks/useUpdate", () => ({
  useUpdate: () => ({ status: { managed: false, update_available: false } }),
}));
// The caption's Dodaios switch draws the voice dot; useVoiceMode would fetch.
vi.mock("@/hooks/useVoiceMode", () => ({
  useVoiceMode: () => ({ connecting: false }),
}));
vi.mock("@/components/MascotGigi", () => ({
  MascotGigi: () => <div data-testid="mascot-gigi" />,
}));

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
afterEach(() => vi.restoreAllMocks());

describe("TopBar caption buttons", () => {
  it("stays minimal without layout menu, theme, or restart controls", () => {
    useEventStore.setState({ activeSection: "agents" });
    render(<TopBar />);
    expect(screen.queryByTestId("theme-toggle")).toBeNull();
    expect(screen.queryByTestId("layout-menu-button")).toBeNull();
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

  it.each(["grid", "threads"] as const)("works independently of the side panel in %s, even maximized", (layout) => {
    useIdeThreadsStore.setState({ layout });
    render(<TopBar />);
    const terminal = screen.getByTestId("thread-terminal-toggle");
    const panel = screen.getByTestId("ide-side-panel-toggle");
    fireEvent.click(panel);
    act(() => useIdeSidePanelStore.getState().setMaximized(true));
    fireEvent.click(terminal);
    expect(terminal.getAttribute("aria-pressed")).toBe("true");
    expect(useIdeSidePanelStore.getState()).toMatchObject({ open: true, maximized: true });
    fireEvent.click(panel);
    expect(screen.getByTestId("thread-terminal-toggle")).toBe(terminal);
    expect(terminal.getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(terminal);
    expect(terminal.getAttribute("aria-pressed")).toBe("false");
  });
});

describe("TopBar section navigation", () => {
  beforeEach(() => {
    resetViewHistory();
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

    render(<TopBar />);

    const minimize = await screen.findByTestId("window-minimize");
    expect(minimize.compareDocumentPosition(screen.getByTestId("window-close")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    delete (window as unknown as { pywebview?: unknown }).pywebview;
  });

  it("uses direct Electron IPC for chrome and window commands without HTTP round-trips", async () => {
    let onChromeListener: ((snap: Record<string, unknown>) => void) | null = null;
    const windowCommand = vi.fn().mockImplementation(async (action: string) => {
      if (action === "maximize") return { ok: true, maximized: true };
      return { ok: true, maximized: true };
    });
    const getWindowChrome = vi.fn().mockResolvedValue({
      ok: true,
      frameless: true,
      controls: "trailing",
      platform: "windows",
      maximized: false,
    });
    const onWindowChromeChange = vi.fn((listener: (snap: Record<string, unknown>) => void) => {
      onChromeListener = listener;
      return () => {
        onChromeListener = null;
      };
    });
    (window as unknown as { dodaiosDesktop?: unknown }).dodaiosDesktop = {
      shell: "electron",
      startFileDrag: () => true,
      windowCommand,
      getWindowChrome,
      onWindowChromeChange,
      setZoom: async () => ({ ok: true }),
      openExternal: async () => ({ ok: true }),
    };
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    try {
      await act(async () => {
        render(<TopBar />);
      });
      expect(getWindowChrome).toHaveBeenCalledTimes(1);
      expect(fetchMock).not.toHaveBeenCalled();

      const minBtn = screen.getByTestId("window-minimize");
      const maxBtn = screen.getByTestId("window-maximize");
      const closeBtn = screen.getByTestId("window-close");
      expect(minBtn).toBeTruthy();
      expect(maxBtn).toBeTruthy();
      expect(closeBtn).toBeTruthy();

      await act(async () => {
        fireEvent.click(maxBtn);
      });
      expect(windowCommand).toHaveBeenCalledWith("maximize", null);
      expect(fetchMock).not.toHaveBeenCalled();

      await act(async () => {
        fireEvent.click(minBtn);
      });
      expect(windowCommand).toHaveBeenCalledWith("minimize", null);

      await act(async () => {
        onChromeListener?.({ ok: true, frameless: true, controls: "trailing", maximized: false });
      });
      await act(async () => {
        fireEvent.click(closeBtn);
      });
      expect(windowCommand).toHaveBeenCalledWith("close", null);
      expect(fetchMock).not.toHaveBeenCalled();
    } finally {
      delete (window as unknown as { dodaiosDesktop?: unknown }).dodaiosDesktop;
    }
  });

  it("retries /api/window/chrome when the backend is briefly warming", async () => {
    vi.useFakeTimers();
    (window as unknown as { pywebview?: { api: object } }).pywebview = { api: {} };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({ ok: false, status: 503 })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ ok: true, frameless: true, controls: "trailing", platform: "windows", maximized: false }),
      });
    vi.stubGlobal("fetch", fetchMock);

    try {
      await act(async () => {
        render(<TopBar />);
      });
      expect(screen.queryByTestId("window-controls")).toBeNull();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(300);
      });
      expect(screen.getByTestId("window-minimize")).toBeTruthy();
      expect(screen.getByTestId("window-maximize")).toBeTruthy();
      expect(screen.getByTestId("window-close")).toBeTruthy();
    } finally {
      vi.useRealTimers();
      delete (window as unknown as { pywebview?: unknown }).pywebview;
    }
  });
});

describe("TopBar carries no place switch", () => {
  afterEach(() => {
    cleanup();
    useEventStore.setState({ activeSection: "chats", solo: false });
  });

  it("offers no Dodaios / IDE surface switch on any section", () => {
    for (const section of ["chats", "agentic-ide", "dictation"] as const) {
      useEventStore.setState({ activeSection: section });
      render(<TopBar />);
      expect(screen.queryByTestId("surface-switch")).toBeNull();
      expect(screen.queryByTestId("surface-dodaios")).toBeNull();
      expect(screen.queryByTestId("surface-ide")).toBeNull();
      cleanup();
    }
  });
});

describe("TopBar Chat / Grid mode switch", () => {
  beforeEach(() => {
    useEventStore.setState({ activeSection: "visualization", solo: false });
    useIdeThreadsStore.setState({ layout: "threads" });
  });
  afterEach(() => {
    cleanup();
    useIdeThreadsStore.setState({ layout: "threads" });
  });

  it("switches between Chat and Grid from the top bar and stays outside the window drag region", () => {
    render(<TopBar />);
    const modeSwitch = screen.getByTestId("topbar-mode-switch");
    const chatBtn = screen.getByTestId("topbar-mode-chat");
    const gridBtn = screen.getByTestId("topbar-mode-grid");

    expect(modeSwitch.closest(".pywebview-drag-region")).toBeNull();
    expect(chatBtn.getAttribute("aria-pressed")).toBe("true");
    expect(gridBtn.getAttribute("aria-pressed")).toBe("false");

    fireEvent.click(gridBtn);
    expect(useIdeThreadsStore.getState().layout).toBe("grid");
    expect(useEventStore.getState().activeSection).toBe("agentic-ide-classic");
    expect(gridBtn.getAttribute("aria-pressed")).toBe("true");
    expect(chatBtn.getAttribute("aria-pressed")).toBe("false");

    fireEvent.click(chatBtn);
    expect(useIdeThreadsStore.getState().layout).toBe("threads");
    expect(useEventStore.getState().activeSection).toBe("agentic-ide");
    expect(chatBtn.getAttribute("aria-pressed")).toBe("true");
    expect(gridBtn.getAttribute("aria-pressed")).toBe("false");
  });

  it("stays out of a solo tool window", () => {
    useEventStore.setState({ solo: true });
    render(<TopBar />);
    expect(screen.queryByTestId("topbar-mode-switch")).toBeNull();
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


it("shows preview identity in the draggable caption only on stamped builds", () => {
  const { rerender } = render(<TopBar />);
  expect(screen.queryByTestId("preview-caption")).toBeNull();
  const meta = document.createElement("meta");
  meta.id = "preview-identity";
  meta.content = "#42 · Settings · abcdef123";
  document.head.append(meta);
  try {
    rerender(<TopBar />);
    const label = screen.getByTestId("preview-caption");
    expect(label.textContent).toBe(meta.content);
    expect(label.parentElement?.textContent).toContain("DEV");
    expect(label.closest(".pywebview-drag-region")).not.toBeNull();
  } finally {
    meta.remove();
  }
});
