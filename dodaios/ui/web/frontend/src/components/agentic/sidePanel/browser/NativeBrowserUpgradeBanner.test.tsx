import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NativeBrowserUpgradeBanner } from "./NativeBrowserUpgradeBanner";

function mockJsonResponse(body: unknown, ok = true) {
  return Promise.resolve({
    ok,
    status: ok ? 200 : 500,
    json: async () => body,
  } as unknown as Response);
}

describe("NativeBrowserUpgradeBanner", () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("renders nothing in a plain web browser without desktop bridge", () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    render(<NativeBrowserUpgradeBanner />);
    expect(screen.queryByTestId("native-browser-upgrade-banner")).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("renders nothing when already inside the Electron desktop shell", () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", true);
    vi.stubGlobal("dodaiosBrowser", { ensureSurface: vi.fn() });
    render(<NativeBrowserUpgradeBanner />);
    expect(screen.queryByTestId("native-browser-upgrade-banner")).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("offers 1-click Enable in pywebview desktop shell and transitions to installing progress", async () => {
    vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", true);
    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url === "/api/ide-browser/shell" && (!init || !init.method || init.method === "GET")) {
        return mockJsonResponse({
          ok: true,
          active_shell: "pywebview",
          native_webcontents: false,
          runtime: {
            engine: "pywebview",
            electron_available: false,
            electron_version: "45.6.1",
            shell_source_ready: true,
            running: false,
            percent: 0,
            detail: "",
            error: "",
          },
        });
      }
      if (url === "/api/ide-browser/shell/install" && init?.method === "POST") {
        return mockJsonResponse({
          ok: true,
          runtime: {
            engine: "pywebview",
            electron_available: false,
            electron_version: "45.6.1",
            shell_source_ready: true,
            running: true,
            percent: 34,
            detail: "Downloading Electron 45.6.1 (34/100 MB)...",
            error: "",
          },
        });
      }
      return mockJsonResponse({}, false);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<NativeBrowserUpgradeBanner />);
    const enableBtn = await screen.findByTestId("native-browser-upgrade-enable");
    fireEvent.click(enableBtn);

    await waitFor(() => {
      const banner = screen.getByTestId("native-browser-upgrade-banner");
      expect(banner.getAttribute("data-state")).toBe("installing");
      expect(banner.textContent).toContain("34%");
    });
    expect(fetchMock).toHaveBeenCalledWith("/api/ide-browser/shell/install", { method: "POST" });
  });

  it("offers 1-click Restart & switch when Electron is downloaded and triggers /api/settings/restart-app", async () => {
    vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", true);
    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url === "/api/ide-browser/shell") {
        return mockJsonResponse({
          ok: true,
          active_shell: "pywebview",
          native_webcontents: false,
          runtime: {
            engine: "electron",
            electron_available: true,
            electron_path: "/data/desktop/electron/runtime/electron",
            electron_version: "45.6.1",
            shell_source_ready: true,
            running: false,
            percent: 100,
            detail: "Ready",
            error: "",
          },
        });
      }
      if (url === "/api/settings/restart-app" && init?.method === "POST") {
        return mockJsonResponse({ ok: true });
      }
      return mockJsonResponse({}, false);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<NativeBrowserUpgradeBanner />);
    const restartBtn = await screen.findByTestId("native-browser-upgrade-restart");
    fireEvent.click(restartBtn);

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith("/api/settings/restart-app", { method: "POST" });
    });
  });
});
