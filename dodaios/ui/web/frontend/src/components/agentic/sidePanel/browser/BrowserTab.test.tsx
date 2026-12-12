import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { BrowserTab } from "./BrowserTab";
import { openLinkInIdeBrowser, useIdeBrowserLinkStore } from "./ideBrowserLinks";

const view = vi.hoisted(() => ({
  control: vi.fn(),
  hook: vi.fn(),
  state: { ready: true, connected: true, manual: true, tabs: [], url: "about:blank" },
}));
vi.mock("@/components/society/card/useBrowserView", () => ({
  useBrowserView: (...args: unknown[]) => {
    view.hook(...args);
    return { canvas: { current: null }, state: view.state, control: view.control };
  },
}));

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

it("lists and imports an external browser profile from the toolbar picker", async () => {
  localStorage.setItem("jarvis.agenticIde.browserUrl.v1", "https://example.com/");
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.endsWith("/api/agentic-ide/browser/profiles") && (!init || init.method !== "POST")) {
      return new Response(JSON.stringify({ ok: true, profiles: [] }), { status: 200 });
    }
    if (url.endsWith("/api/agentic-ide/browser/external-profiles")) {
      return new Response(
        JSON.stringify({
          ok: true,
          profiles: [
            {
              id: "chrome-default-1234",
              browser: "chrome",
              browser_label: "Google Chrome",
              profile_name: "Default",
              display_name: "Work",
              email: "work@example.com",
              path: "/fake/chrome/Default",
              platform_note: "Windows App-Bound Encryption restricts decrypting Chromium cookies.",
            },
          ],
        }),
        { status: 200 },
      );
    }
    if (url.endsWith("/api/agentic-ide/browser/profiles/import") && init?.method === "POST") {
      return new Response(
        JSON.stringify({
          ok: true,
          profile: {
            id: "chrome-work-abcd",
            name: "Google Chrome · Work",
            browser: "chrome",
            browser_label: "Google Chrome",
            source_profile_name: "Default",
            source_path: "/fake/chrome/Default",
            profile_dir: "/data/ide_browser_profiles/chrome-work-abcd",
            imported_at: "2026-12-11T00:00:00Z",
            imported_items: ["bookmarks", "preferences"],
            cookie_count: 0,
            bookmark_count: 12,
            platform_note: "Windows App-Bound Encryption restricts decrypting Chromium cookies.",
          },
        }),
        { status: 200 },
      );
    }
    return new Response(JSON.stringify({ ok: false }), { status: 404 });
  });
  vi.stubGlobal("fetch", fetchMock);

  render(<BrowserTab />);
  fireEvent.click(screen.getByTestId("ide-browser-profile-picker"));
  expect(await screen.findByTestId("ide-browser-external-chrome-default-1234")).toBeTruthy();
  expect(
    screen.getByText("Windows App-Bound Encryption restricts decrypting Chromium cookies."),
  ).toBeTruthy();

  fireEvent.click(screen.getByTestId("ide-browser-import-btn-chrome-default-1234"));
  expect(await screen.findByTestId("ide-browser-imported-chrome-work-abcd")).toBeTruthy();
  expect(screen.getByTestId("ide-browser-profile-status").textContent).toContain(
    "Google Chrome · Work",
  );
});
