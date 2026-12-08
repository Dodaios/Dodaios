import { act, cleanup, render, screen } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

let App: typeof import("@/App").default;
let useEventStore: typeof import("@/store/events").useEventStore;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/hooks/useWebSocket", () => ({ useWebSocket: () => undefined }));
  vi.doMock("@/hooks/useBrainStatus", () => ({ useBrainStatus: () => undefined }));
  vi.doMock("@/hooks/useVoiceStatus", () => ({ useVoiceStatus: () => undefined }));
  vi.doMock("@/hooks/useAssistantNameSeed", () => ({
    useAssistantNameSeed: () => undefined,
  }));
  vi.doMock("@/hooks/useCodingMode", () => ({ useCodingMode: () => undefined }));
  vi.doMock("@/hooks/useSocietyWarmup", () => ({ useSocietyWarmup: () => undefined }));
  vi.doMock("@/hooks/useResizablePane", () => ({
    useResizablePane: () => ({
      size: 280,
      isResizing: false,
      startResize: vi.fn(),
      reset: vi.fn(),
      nudge: vi.fn(),
    }),
  }));
  vi.doMock("@/lib/dictationTarget", () => ({
    installDictationFocusTracker: () => vi.fn(),
  }));

  vi.doMock("@/components/layout/Sidebar", () => ({
    SIDEBAR_DEFAULT_WIDTH: 280,
    SIDEBAR_RAIL_WIDTH: 56,
    SIDEBAR_RAIL_AT_WIDTH: 168,
    // App.tsx remembers the sidebar width under this key, so the mock has to
    // carry it too or the shell throws before it renders anything.
    SIDEBAR_WIDTH_STORAGE_KEY: "jarvis.sidebar.width.v3",
    Sidebar: () => <aside data-testid="sidebar" />,
  }));
  vi.doMock("@/components/layout/PaneResizer", () => ({
    PaneResizer: () => <div data-testid="sidebar-resizer" />,
  }));
  vi.doMock("@/components/layout/TopBar", () => ({
    TopBar: () => <div data-testid="topbar" />,
  }));
  vi.doMock("@/components/layout/MainView", () => ({
    MainView: () => <div data-testid="main-view" />,
  }));
  vi.doMock("@/components/layout/InputIsolationBanner", () => ({
    InputIsolationBanner: () => null,
  }));
  vi.doMock("@/components/layout/VoiceWarmingBanner", () => ({
    VoiceWarmingBanner: () => null,
  }));
  vi.doMock("@/components/voice/SubscriptionRealtimeTransportBroker", () => ({
    SubscriptionRealtimeTransportBroker: () => null,
  }));
  vi.doMock("@/components/voice/BrowserRealtimeControl", () => ({
    BrowserRealtimeControl: () => null,
    hasEmbeddedDesktopBridge: () => false,
  }));
  vi.doMock("@/components/ToastLayer", () => ({ ToastLayer: () => null }));
  vi.doMock("@/components/EditContextMenu", () => ({ EditContextMenu: () => null }));
  vi.doMock("@/components/DodaiosDock", () => ({ DodaiosDock: () => null }));
  vi.doMock("@/components/CliConnectPoller", () => ({ CliConnectPoller: () => null }));
  vi.doMock("@/components/onboarding/OnboardingGate", () => ({
    OnboardingGate: () => null,
  }));
  ({ default: App } = await import("@/App"));
  ({ useEventStore } = await import("@/store/events"));
});

afterAll(() => {
  vi.doUnmock("@/hooks/useWebSocket");
  vi.doUnmock("@/hooks/useBrainStatus");
  vi.doUnmock("@/hooks/useVoiceStatus");
  vi.doUnmock("@/hooks/useAssistantNameSeed");
  vi.doUnmock("@/hooks/useCodingMode");
  vi.doUnmock("@/hooks/useSocietyWarmup");
  vi.doUnmock("@/hooks/useResizablePane");
  vi.doUnmock("@/lib/dictationTarget");
  vi.doUnmock("@/components/layout/Sidebar");
  vi.doUnmock("@/components/layout/PaneResizer");
  vi.doUnmock("@/components/layout/TopBar");
  vi.doUnmock("@/components/layout/MainView");
  vi.doUnmock("@/components/layout/InputIsolationBanner");
  vi.doUnmock("@/components/layout/VoiceWarmingBanner");
  vi.doUnmock("@/components/voice/SubscriptionRealtimeTransportBroker");
  vi.doUnmock("@/components/voice/BrowserRealtimeControl");
  vi.doUnmock("@/components/ToastLayer");
  vi.doUnmock("@/components/EditContextMenu");
  vi.doUnmock("@/components/DodaiosDock");
  vi.doUnmock("@/components/CliConnectPoller");
  vi.doUnmock("@/components/onboarding/OnboardingGate");
  vi.resetModules();
});

beforeEach(() => {
  window.history.replaceState(null, "", "/");
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false }));
  useEventStore.setState({
    activeSection: "chats",
    solo: false,
  });
});

afterEach(async () => {
  cleanup();
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  useEventStore.setState({
    activeSection: "chats",
    solo: false,
  });
  window.history.replaceState(null, "", "/");
});

describe("App shell", () => {
  it("keeps the main sidebar while Settings floats over the app", () => {
    render(<App />);
    expect(screen.getByTestId("sidebar")).toBeTruthy();

    act(() => useEventStore.setState({ activeSection: "profile" }));
    expect(screen.getByTestId("sidebar")).toBeTruthy();
  });

  it("offers the same sidebar and the same drag seam on every page", () => {
    render(<App />);
    // One sidebar: beside the conversation, a coding thread and a page alike.
    const width = screen.getByTestId("sidebar").style.width;
    for (const section of ["chats", "agentic-ide", "visualization", "chats"] as const) {
      act(() => useEventStore.setState({ activeSection: section }));
      expect(screen.getByTestId("sidebar-resizer"), section).toBeTruthy();
      expect(screen.getByTestId("sidebar").style.width, section).toBe(width);
    }
    // And no switch between two places anywhere in the window.
    expect(screen.queryByTestId("surface-switch")).toBeNull();
    expect(screen.queryByTestId("ide-layout-switch")).toBeNull();
  });

  it("paints the sections on the flat theme ground, with no wallpaper layer", () => {
    render(<App />);

    // Wallpapers were removed (2026-09-30): the app has one ground, the theme
    // colour, and nothing is layered behind the sections.
    expect(screen.queryByTestId("jarvis-desktop-wallpaper")).toBeNull();
    expect(
      screen.getByTestId("main-view").parentElement?.classList.contains("jarvis-section-stage"),
    ).toBe(true);
    expect(document.documentElement.classList.contains("jarvis-wallpaper")).toBe(false);
  });

  it.each(["agents", "docs", "memory"] as const)("gives the %s section the whole window", (section) => {
    useEventStore.setState({ activeSection: section });

    render(<App />);

    expect(screen.queryByTestId("sidebar")).toBeNull();
    expect(screen.queryByTestId("sidebar-resizer")).toBeNull();
    expect(screen.getByTestId("main-view")).toBeTruthy();
  });

  it("keeps the sidebar reachable in the main window", () => {
    useEventStore.setState({
      activeSection: "agentic-ide",
    });

    render(<App />);

    expect(screen.getByTestId("sidebar")).toBeTruthy();
    expect(screen.getByTestId("sidebar-resizer")).toBeTruthy();
  });

  it("keeps the navigation rail visible in the coding workspace", () => {
    useEventStore.setState({
      activeSection: "agentic-ide",
    });

    render(<App />);

    expect(screen.getByTestId("sidebar")).toBeTruthy();
    expect(screen.getByTestId("sidebar-resizer")).toBeTruthy();
    expect(
      screen.getByTestId("main-view").parentElement?.classList.contains("jarvis-section-stage"),
    ).toBe(true);
  });

  it("keeps a solo tool window free of the app navigation", () => {
    useEventStore.setState({
      activeSection: "agentic-ide",
      solo: true,
    });

    render(<App />);

    expect(screen.queryByTestId("sidebar")).toBeNull();
    // The caption stays: it is that window's title bar.
    expect(screen.getByTestId("topbar")).toBeTruthy();
    expect(
      screen.getByTestId("main-view").parentElement?.classList.contains("jarvis-section-stage"),
    ).toBe(true);
  });
});
