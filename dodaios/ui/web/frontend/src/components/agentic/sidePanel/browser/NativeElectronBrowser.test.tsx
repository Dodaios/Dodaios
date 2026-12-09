import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
  ElectronBrowserBridge,
  ElectronBrowserShortcut,
  ElectronBrowserState,
} from "@/lib/electronBrowser";
import { BrowserTab } from "./BrowserTab";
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
  };

  vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", true);
  vi.stubGlobal("__DODAIOS_SHELL", "electron");
  vi.stubGlobal("dodaiosBrowser", bridge);
  return {
    bridge,
    emitState: (s: ElectronBrowserState) => stateListener?.(s),
    emitShortcut: (p: ElectronBrowserShortcut) => shortcutListener?.(p),
  };
}

beforeEach(() => {
  localStorage.clear();
  useIdeBrowserLinkStore.setState({ pending: null });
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
});
