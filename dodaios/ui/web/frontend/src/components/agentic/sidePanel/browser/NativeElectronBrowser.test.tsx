import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
  ElectronBrowserAnnotationsEvent,
  ElectronBrowserBridge,
  ElectronBrowserShortcut,
  ElectronBrowserState,
} from "@/lib/electronBrowser";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { SidePanelOnScreen } from "../sidePanelOnScreen";
import { BrowserTab } from "./BrowserTab";
import { useBrowserAnnotationsStore } from "./browserAnnotations";
import { openLinkInIdeBrowser, useIdeBrowserLinkStore } from "./ideBrowserLinks";

function makeState(overrides: Partial<ElectronBrowserState> = {}): ElectronBrowserState {
  return {
    surfaceId: "ide-browser",
    partition: "persist:dodaios-browser-ide-browser",
    visible: true,
    occluded: false,
    activeTabId: "tab_1",
    url: "https://example.com/",
    title: "Example Domain",
    favicon: "",
    isLoading: false,
    canGoBack: true,
    canGoForward: false,
    zoomFactor: 1.0,
    devToolsOpen: false,
    errorText: "",
    findResult: null,
    cdpUrl: "http://127.0.0.1:49000",
    tabs: [
      {
        id: "tab_1",
        url: "https://example.com/",
        title: "Example Domain",
        favicon: "",
        isLoading: false,
      },
    ],
    ...overrides,
  };
}

function installFakeBridge(initialState: ElectronBrowserState) {
  let stateListener: ((s: ElectronBrowserState) => void) | null = null;
  let shortcutListener: ((p: ElectronBrowserShortcut) => void) | null = null;
  let annotationsListener: ((p: ElectronBrowserAnnotationsEvent) => void) | null = null;

  const bridge: ElectronBrowserBridge = {
    ensureSurface: vi.fn().mockResolvedValue(initialState),
    setBounds: vi.fn().mockResolvedValue({ ok: true }),
    setVisible: vi.fn().mockResolvedValue({ ok: true }),
    setOccluded: vi.fn().mockResolvedValue({ ok: true }),
    navigate: vi.fn().mockResolvedValue({ ok: true, state: initialState }),
    newTab: vi.fn().mockResolvedValue({ ok: true, tabId: "tab_2", state: initialState }),
    switchTab: vi.fn().mockResolvedValue({ ok: true, state: initialState }),
    closeTab: vi.fn().mockResolvedValue({ ok: true, state: initialState }),
    action: vi.fn().mockResolvedValue({ ok: true }),
    captureSnapshot: vi.fn().mockResolvedValue({
      ok: true,
      dataUrl: "data:image/png;base64,iVBORw0KGgo=",
    }),
    setAnnotateMode: vi.fn().mockResolvedValue({ ok: true, annotateMode: true, annotations: [] }),
    syncAnnotations: vi.fn().mockResolvedValue({ ok: true, annotations: [] }),
    focusAnnotation: vi.fn().mockResolvedValue({ ok: true }),
    captureAnnotatedSnapshot: vi.fn().mockResolvedValue({
      ok: true,
      dataUrl: "data:image/png;base64,iVBORw0KGgo=",
      annotations: [],
      url: initialState.url,
      title: initialState.title,
    }),
    getState: vi.fn().mockResolvedValue(initialState),
    getCdpTarget: vi.fn().mockResolvedValue({ ok: true, cdpTargetId: "T1" }),
    destroySurface: vi.fn().mockResolvedValue({ ok: true }),
    onState: vi.fn((cb) => {
      stateListener = cb;
      return () => {
        stateListener = null;
      };
    }),
    onShortcut: vi.fn((cb) => {
      shortcutListener = cb;
      return () => {
        shortcutListener = null;
      };
    }),
    onAnnotations: vi.fn((cb) => {
      annotationsListener = cb;
      return () => {
        annotationsListener = null;
      };
    }),
  };

  vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", true);
  vi.stubGlobal("__DODAIOS_SHELL", "electron");
  vi.stubGlobal("dodaiosBrowser", bridge);
  return {
    bridge,
    emitState: (s: ElectronBrowserState) => stateListener?.(s),
    emitShortcut: (p: ElectronBrowserShortcut) => shortcutListener?.(p),
    emitAnnotations: (p: ElectronBrowserAnnotationsEvent) => annotationsListener?.(p),
  };
}

beforeEach(() => {
  localStorage.clear();
  useIdeBrowserLinkStore.setState({ pending: null });
  useBrowserAnnotationsStore.setState({ byTarget: {}, pendingScreenshots: {}, focusNonce: {} });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("NativeElectronBrowser via BrowserTab", () => {
  it("renders native multi-tab Electron browser when window.dodaiosBrowser exists", async () => {
    const initial = makeState({
      tabs: [
        { id: "tab_1", url: "https://example.com/", title: "Example", favicon: "", isLoading: false },
        { id: "tab_2", url: "https://github.com/", title: "GitHub", favicon: "", isLoading: false },
      ],
    });
    const { bridge } = installFakeBridge(initial);

    render(<BrowserTab />);
    await act(async () => {
      await Promise.resolve();
    });

    expect(screen.getByTestId("ide-browser-tab").dataset.browserEngine).toBe(
      "electron-webcontentsview",
    );
    expect(screen.getAllByTestId("electron-browser-tab")).toHaveLength(2);

    // Switch tab
    fireEvent.click(screen.getByText("GitHub"));
    expect(bridge.switchTab).toHaveBeenCalledWith("ide-browser", "tab_2");

    // New tab
    fireEvent.click(screen.getByTestId("electron-browser-new-tab"));
    expect(bridge.newTab).toHaveBeenCalledWith("ide-browser", "");

    // Back / Reload / DevTools
    fireEvent.click(screen.getByRole("button", { name: "Go back" }));
    expect(bridge.action).toHaveBeenCalledWith("ide-browser", "back");

    fireEvent.click(screen.getByRole("button", { name: "Reload" }));
    expect(bridge.action).toHaveBeenCalledWith("ide-browser", "reload");

    fireEvent.click(screen.getByTestId("electron-browser-devtools"));
    expect(bridge.action).toHaveBeenCalledWith("ide-browser", "devtools");

    // Open in external browser delegates to Electron's desktop bridge
    const openExternal = vi.fn().mockResolvedValue({ ok: true });
    vi.stubGlobal("dodaiosDesktop", {
      shell: "electron",
      startFileDrag: vi.fn(),
      windowCommand: vi.fn(),
      setZoom: vi.fn(),
      openExternal,
    });
    fireEvent.click(screen.getByRole("button", { name: "Open in your browser" }));
    expect(openExternal).toHaveBeenCalledWith("https://example.com/");
  });

  it("supports Find-in-Page bar, match counts, zoom reset, and queued IDE links", async () => {
    const initial = makeState({ zoomFactor: 1.25 });
    const { bridge, emitState, emitShortcut } = installFakeBridge(initial);

    render(<BrowserTab />);
    await act(async () => {
      await Promise.resolve();
    });

    // Zoom pill shown and resets to 1.0 on click
    const zoomBtn = screen.getByTestId("electron-browser-zoom-reset");
    expect(zoomBtn.textContent).toBe("125%");
    fireEvent.click(zoomBtn);
    expect(bridge.action).toHaveBeenCalledWith("ide-browser", "zoom", { factor: 1.0 });

    // Open Find-in-Page via native shortcut event
    act(() => {
      emitShortcut({ surfaceId: "ide-browser", action: "find" });
    });
    const findInput = screen.getByTestId("electron-browser-find-input");
    fireEvent.change(findInput, { target: { value: "Dodaios" } });
    expect(bridge.action).toHaveBeenCalledWith("ide-browser", "find", {
      text: "Dodaios",
      forward: true,
      findNext: false,
    });

    act(() => {
      emitState(
        makeState({
          findResult: { activeMatchOrdinal: 2, matches: 5, finalUpdate: true },
        }),
      );
    });
    expect(screen.getByText("2/5")).toBeTruthy();

    // Queued IDE link opens in a new tab when current tab already shows a page
    await act(async () => {
      await openLinkInIdeBrowser("https://docs.python.org/");
    });
    expect(bridge.newTab).toHaveBeenCalledWith("ide-browser", "https://docs.python.org/");
  });

  it("toggles annotation mode, saves comments via the native composer, and auto-attaches them live to the active composer", async () => {
    const initial = makeState({ url: "http://localhost:5173/", title: "Local App" });
    const { bridge, emitAnnotations } = installFakeBridge(initial);
    useIdeThreadsStore.setState({
      selection: { projectId: "proj-1", sessionId: "sess-42" },
    });

    (bridge.captureAnnotatedSnapshot as ReturnType<typeof vi.fn>).mockResolvedValue({
      ok: true,
      dataUrl: "data:image/png;base64,iVBORw0KGgo=",
      annotations: [],
      url: "http://localhost:5173/",
      title: "Local App",
    });

    render(<BrowserTab />);
    await act(async () => {
      await Promise.resolve();
    });

    fireEvent.click(screen.getByTestId("electron-browser-annotate-toggle"));
    expect(bridge.setAnnotateMode).toHaveBeenCalledWith(
      "ide-browser",
      true,
      expect.objectContaining({ save: "Save" }),
    );

    // Selecting an element in the page opens the Dodaios-native composer with dictation mic
    act(() => {
      emitAnnotations({
        surfaceId: "ide-browser",
        tabId: "tab_1",
        annotateMode: true,
        annotations: [],
        draft: {
          mode: "new",
          kind: "element",
          url: "http://localhost:5173/",
          pageTitle: "Local App",
          rect: { x: 0, y: 0, width: 1200, height: 64 },
          pageRect: { x: 0, y: 0, width: 1200, height: 64 },
          viewport: { width: 1200, height: 800, scrollX: 0, scrollY: 0, dpr: 1 },
          element: { tagName: "header", selector: "header.main" },
        },
      });
    });

    expect(screen.getByTestId("browser-annotation-composer")).toBeTruthy();
    expect(screen.getByTestId("dictation-button")).toBeTruthy();

    fireEvent.change(screen.getByTestId("browser-annotation-input"), {
      target: { value: "Make header sticky" },
    });

    await act(async () => {
      fireEvent.click(screen.getByTestId("browser-annotation-save"));
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(screen.getAllByTestId("browser-annotation-pill")).toHaveLength(1);
    expect(screen.getByTestId("electron-browser-annotate-count").textContent).toBe("1");
    expect(bridge.captureAnnotatedSnapshot).toHaveBeenCalledWith("ide-browser");
    const staged = useBrowserAnnotationsStore.getState().byTarget["sess-42"];
    expect(staged).toHaveLength(1);
    expect(staged[0].annotations[0].comment).toBe("Make header sticky");
    expect(staged[0].screenshotDataUrl).toBe("data:image/png;base64,iVBORw0KGgo=");
    expect(useBrowserAnnotationsStore.getState().pendingScreenshots["sess-42"]).toHaveLength(1);
  });
  it("falls back to interactive snapshot annotation overlay when native IPC handler is unavailable", async () => {
    const initial = makeState({ url: "https://github.com/", title: "GitHub" });
    const { bridge } = installFakeBridge(initial);
    (bridge.setAnnotateMode as ReturnType<typeof vi.fn>).mockRejectedValue(
      new Error("No handler registered for 'dodaios:browser:set-annotate-mode'"),
    );

    render(<BrowserTab />);
    await act(async () => {
      await Promise.resolve();
    });

    await act(async () => {
      fireEvent.click(screen.getByTestId("electron-browser-annotate-toggle"));
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(screen.getByTestId("fallback-annotation-overlay")).toBeTruthy();
    // Right-click opens context menu inside the fallback overlay
    fireEvent.contextMenu(screen.getByTestId("fallback-annotation-overlay"), {
      clientX: 40,
      clientY: 50,
    });
    expect(screen.getByTestId("fallback-annotation-context-menu")).toBeTruthy();

    // Clicking "Annotate page" in the context menu opens the Dodaios-native composer with dictation mic
    fireEvent.click(screen.getByRole("menuitem", { name: "Annotate page" }));
    expect(screen.getByTestId("browser-annotation-composer")).toBeTruthy();
    expect(screen.getByTestId("dictation-button")).toBeTruthy();

    fireEvent.change(screen.getByTestId("browser-annotation-input"), {
      target: { value: "Make hero title larger" },
    });
    fireEvent.click(screen.getByTestId("browser-annotation-save"));
    expect(screen.getAllByTestId("browser-annotation-pill")).toHaveLength(1);
  });

  it("hides the native surface on pagehide/beforeunload and when SidePanelOnScreen turns false", async () => {
    const initial = makeState({ url: "https://github.com/", title: "GitHub" });
    const { bridge } = installFakeBridge(initial);

    const view = render(
      <SidePanelOnScreen.Provider value={true}>
        <BrowserTab />
      </SidePanelOnScreen.Provider>,
    );
    await act(async () => {
      await Promise.resolve();
    });

    const stage = screen.getByTestId("electron-browser-stage");
    vi.spyOn(stage, "getBoundingClientRect").mockReturnValue({
      left: 500,
      top: 120,
      right: 1000,
      bottom: 720,
      width: 500,
      height: 600,
      x: 500,
      y: 120,
      toJSON: () => ({}),
    } as DOMRect);

    // Switching away from the browser tab or closing the side panel drops
    // SidePanelOnScreen to false and immediately hides the native view.
    (bridge.setVisible as ReturnType<typeof vi.fn>).mockClear();
    view.rerender(
      <SidePanelOnScreen.Provider value={false}>
        <BrowserTab />
      </SidePanelOnScreen.Provider>,
    );
    expect(bridge.setVisible).toHaveBeenCalledWith("ide-browser", false);

    // Page unload / manual reload also hides the native view immediately.
    (bridge.setVisible as ReturnType<typeof vi.fn>).mockClear();
    fireEvent(window, new Event("pagehide"));
    expect(bridge.setVisible).toHaveBeenCalledWith("ide-browser", false);

    (bridge.setVisible as ReturnType<typeof vi.fn>).mockClear();
    fireEvent(window, new Event("beforeunload"));
    expect(bridge.setVisible).toHaveBeenCalledWith("ide-browser", false);
  });

  it("does not re-occlude the native view when a slow snapshot resolves after a dialog closes", async () => {
    const initial = makeState({ url: "https://github.com/", title: "GitHub" });
    const { bridge } = installFakeBridge(initial);
    let resolveSnap: ((res: { ok: boolean; dataUrl: string }) => void) | null = null;
    (bridge.captureSnapshot as ReturnType<typeof vi.fn>).mockImplementation(
      () =>
        new Promise<{ ok: boolean; dataUrl: string }>((resolve) => {
          resolveSnap = resolve;
        }),
    );

    render(<BrowserTab />);
    await act(async () => {
      await Promise.resolve();
    });

    const stage = screen.getByTestId("electron-browser-stage");
    vi.spyOn(stage, "getBoundingClientRect").mockReturnValue({
      left: 500,
      top: 120,
      right: 1000,
      bottom: 720,
      width: 500,
      height: 600,
      x: 500,
      y: 120,
      toJSON: () => ({}),
    } as DOMRect);

    const dialog = document.createElement("div");
    dialog.setAttribute("role", "dialog");
    vi.spyOn(dialog, "getBoundingClientRect").mockReturnValue({
      left: 400,
      top: 80,
      right: 900,
      bottom: 500,
      width: 500,
      height: 420,
      x: 400,
      y: 80,
      toJSON: () => ({}),
    } as DOMRect);

    await act(async () => {
      document.body.appendChild(dialog);
      await Promise.resolve();
    });
    expect(bridge.setBounds).toHaveBeenLastCalledWith(
      "ide-browser",
      expect.objectContaining({ x: 500, y: 120, width: 500, height: 600 }),
      { visible: true, occluded: true },
    );

    // Close the dialog before the snapshot finishes.
    await act(async () => {
      dialog.remove();
      await Promise.resolve();
    });
    expect(bridge.setBounds).toHaveBeenLastCalledWith(
      "ide-browser",
      expect.objectContaining({ x: 500, y: 120, width: 500, height: 600 }),
      { visible: true, occluded: false },
    );

    await act(async () => {
      resolveSnap?.({ ok: true, dataUrl: "data:image/png;base64,late" });
      await Promise.resolve();
    });
    expect(bridge.setOccluded).not.toHaveBeenCalledWith("ide-browser", true);
    expect(screen.queryByTestId("electron-browser-occlusion-snapshot")).toBeNull();
  });

  it("clears stale /sorry/index challenge tabs and storage on open and searches with DuckDuckGo by default", async () => {
    const sorryUrl =
      "https://www.google.com/sorry/index?continue=https://www.google.com/search%3Fq%3Dweather%2520berlin";
    localStorage.setItem("jarvis.agenticIde.browserUrl.v1", sorryUrl);

    const emptyState = makeState({
      activeTabId: null,
      url: "",
      title: "",
      tabs: [],
    });
    const staleState = makeState({
      activeTabId: "tab_sorry",
      url: sorryUrl,
      title: "",
      tabs: [
        { id: "tab_sorry", url: sorryUrl, title: "", favicon: "", isLoading: false },
      ],
    });
    const { bridge } = installFakeBridge(staleState);
    (bridge.closeTab as ReturnType<typeof vi.fn>).mockResolvedValue({
      ok: true,
      state: emptyState,
    });

    render(<BrowserTab />);
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });

    // Stored /sorry/index URL was discarded before calling ensureSurface
    expect(bridge.ensureSurface).toHaveBeenCalledWith("ide-browser", { url: undefined });
    // Any stale /sorry/index tab still alive in the Electron surface is closed on open
    expect(bridge.closeTab).toHaveBeenCalledWith("ide-browser", "tab_sorry");
    expect(localStorage.getItem("jarvis.agenticIde.browserUrl.v1")).toBeNull();

    // Clean start page is shown with DuckDuckGo selected by default
    expect(screen.getByTestId("browser-search-engine-duckduckgo").getAttribute("aria-checked")).toBe("true");

    // Searching from the start page opens a new tab on DuckDuckGo (since tabs list is empty)
    const addressInput = screen.getByTestId("ide-browser-address");
    fireEvent.change(addressInput, { target: { value: "weather berlin" } });
    fireEvent.submit(addressInput.closest("form")!);

    expect(bridge.newTab).toHaveBeenCalledWith(
      "ide-browser",
      "https://duckduckgo.com/?q=weather%20berlin",
    );
    expect(localStorage.getItem("jarvis.agenticIde.browserUrl.v1")).toBe(
      "https://duckduckgo.com/?q=weather%20berlin",
    );
  });

  it("forgets persisted URL when a tab redirects to a challenge page or all tabs are closed", async () => {
    const initial = makeState({ url: "https://example.com/", title: "Example" });
    const { emitState } = installFakeBridge(initial);

    render(<BrowserTab />);
    await act(async () => {
      await Promise.resolve();
    });

    expect(localStorage.getItem("jarvis.agenticIde.browserUrl.v1")).toBe("https://example.com/");

    act(() => {
      emitState(
        makeState({
          url: "https://www.google.com/sorry/index?continue=https://www.google.com/search%3Fq%3Dtest",
        }),
      );
    });
    expect(localStorage.getItem("jarvis.agenticIde.browserUrl.v1")).toBeNull();

    act(() => {
      emitState(makeState({ url: "https://github.com/", title: "GitHub" }));
    });
    expect(localStorage.getItem("jarvis.agenticIde.browserUrl.v1")).toBe("https://github.com/");

    act(() => {
      emitState(makeState({ activeTabId: null, url: "", title: "", tabs: [] }));
    });
    expect(localStorage.getItem("jarvis.agenticIde.browserUrl.v1")).toBeNull();
  });
});
