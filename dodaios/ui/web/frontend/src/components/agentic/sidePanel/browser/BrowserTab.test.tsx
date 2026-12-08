import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, expect, it, vi } from "vitest";

const view = {
  control: vi.fn(),
  hook: vi.fn(),
  state: { ready: true, connected: true, manual: true, tabs: [], url: "about:blank" },
};

let BrowserTab: typeof import("./BrowserTab").BrowserTab;
let openLinkInIdeBrowser: typeof import("./ideBrowserLinks").openLinkInIdeBrowser;
let useIdeBrowserLinkStore: typeof import("./ideBrowserLinks").useIdeBrowserLinkStore;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/components/society/card/useBrowserView", () => ({
    useBrowserView: (...args: unknown[]) => {
      view.hook(...args);
      return { canvas: { current: null }, state: view.state, control: view.control };
    },
  }));
  ({ BrowserTab } = await import("./BrowserTab"));
  ({ openLinkInIdeBrowser, useIdeBrowserLinkStore } = await import("./ideBrowserLinks"));
});

afterAll(() => {
  vi.doUnmock("@/components/society/card/useBrowserView");
  vi.resetModules();
});

beforeEach(() => {
  localStorage.clear();
  view.control.mockClear();
  view.hook.mockClear();
  useIdeBrowserLinkStore.setState({ pending: null });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("opens a queued IDE link exactly once in the dedicated browser without Chrome setup", async () => {
  localStorage.setItem("jarvis.agenticIde.browserBuiltin.v1", "1");
  vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", true);
  await openLinkInIdeBrowser("https://example.com/");
  render(<BrowserTab />);
  expect(view.hook).toHaveBeenCalledWith("ide-browser-panel", true, true);
  expect(view.control.mock.calls.filter(([op]) => op === "navigate")).toEqual([
    ["navigate", { url: "https://example.com/" }],
  ]);
  expect(useIdeBrowserLinkStore.getState().pending).toBeNull();
  expect(screen.queryByTestId("ide-browser-frame")).toBeNull();
});

it("uses Chromium's own browsing history and reload", () => {
  localStorage.setItem("jarvis.agenticIde.browserUrl.v1", "https://example.com/");
  render(<BrowserTab />);
  for (const name of ["Go back", "Go forward", "Reload"]) fireEvent.click(screen.getByRole("button", { name }));
  expect(view.control.mock.calls.slice(-3)).toEqual([["back"], ["forward"], ["reload"]]);
});


it("shows a local start page and opens a shortcut without a search round trip", () => {
  render(<BrowserTab />);
  expect(screen.getByRole("heading", { name: "Browser" })).toBeTruthy();
  expect(view.hook).toHaveBeenLastCalledWith("ide-browser-panel", false, true);
  fireEvent.click(screen.getByRole("button", { name: "GitHub" }));
  expect(view.control).toHaveBeenCalledWith("navigate", { url: "https://github.com/" });
  expect(screen.queryByRole("heading", { name: "Browser" })).toBeNull();
});
