import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

// AppearanceRow inside AppSettingsGroup consumes useTheme, but this suite's
// subject is the autostart row. Stub the hook so the group renders without a
// ThemeProvider — mounting the real provider would also fire its own
// /api/settings/appearance fetch and consume the sequenced fetch mocks below.
vi.mock("@/hooks/useTheme", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useTheme")>()),
  useTheme: () => ({
    theme: "dark" as const,
    preference: "dark" as const,
    setPreference: vi.fn(),
    toggle: vi.fn(),
  }),
}));

// Same reason: the HTML links and call-behavior rows read their own settings.
vi.mock("@/views/settings/HtmlLinkRow", () => ({ HtmlLinkRow: () => null }));
vi.mock("@/views/settings/CallBehaviorRows", () => ({
  OrbOnlyCallRow: () => null,
  SpeakCallsRow: () => null,
}));

import { AppSettingsGroup } from "./AppSettingsGroup";

// A supported desktop host with autostart enabled (the default after the
// spec-aligned config change). Mirrors GET /api/settings/autostart.
const SUPPORTED_ON = {
  enabled: true,
  supported: true,
  installed: true,
  matches_spec: true,
  platform: "win32",
  mechanism: "none",
  resolved_command: "pythonw.exe -m dodaios.ui.web.launcher",
  entry_path: "C:\\Users\\me\\...\\Startup\\Personal Jarvis.lnk",
  detail: "Autostart entry is current.",
};

// Windows host where only the throttled startup-shortcut fallback is active:
// the UI must offer the one-time "enable instant start" upgrade.
const WIN_SHORTCUT_FALLBACK = {
  ...{
    enabled: true,
    supported: true,
    installed: true,
    matches_spec: true,
    platform: "win32",
    resolved_command: "pythonw.exe -m dodaios.ui.web.launcher",
    entry_path: "C:\\Users\\me\\...\\Startup\\Personal Jarvis.lnk",
    detail: "Autostart via startup shortcut.",
  },
  mechanism: "shortcut",
};

// Windows host already upgraded to the logon scheduled task (instant start).
const WIN_TASK = {
  enabled: true,
  supported: true,
  installed: true,
  matches_spec: true,
  platform: "win32",
  mechanism: "scheduled_task",
  resolved_command: "pythonw.exe -m dodaios.ui.web.launcher",
  entry_path: "Task Scheduler\\Personal Jarvis Autostart",
  detail: "Autostart enabled via scheduled task.",
};

// A headless host (no display): the toggle must persist intent but cannot
// create an OS entry, so the switch is disabled with an honest caption.
const HEADLESS = {
  enabled: true,
  supported: false,
  installed: false,
  matches_spec: false,
  platform: "linux",
  resolved_command: "python3 -m dodaios.ui.web.launcher",
  entry_path: null,
  detail: "Autostart-at-login is not available on this host (no display).",
};

afterEach(() => vi.restoreAllMocks());

describe("AppSettingsGroup", () => {
  it("renders the 'App settings' heading and the 'Launch app at login' toggle (ON)", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({ ok: true, json: async () => SUPPORTED_ON }),
    );
    render(<AppSettingsGroup />);

    // The mockup's two visible strings.
    expect(screen.getByText("App settings")).toBeTruthy();
    expect(screen.getByText("Launch app at login")).toBeTruthy();

    // Once GET resolves, the switch reflects the enabled config and is enabled.
    await waitFor(() => {
      const sw = screen.getByRole("switch", { name: "Launch app at login" });
      expect(sw.getAttribute("aria-checked")).toBe("true");
      expect(sw.hasAttribute("disabled")).toBe(false);
    });
  });

  it("disables the toggle with an honest caption on a headless host", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({ ok: true, json: async () => HEADLESS }),
    );
    render(<AppSettingsGroup />);

    await waitFor(() => {
      const sw = screen.getByRole("switch", { name: "Launch app at login" });
      expect(sw.hasAttribute("disabled")).toBe(true);
    });
    expect(
      screen.getByText(/autostart-at-login is not available on this host/i),
    ).toBeTruthy();
    expect(
      screen.getByText(/keep awake is not available on this host/i),
    ).toBeTruthy();
  });

  it("offers the 'Enable instant start' upgrade on a Windows shortcut fallback", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({ ok: true, json: async () => WIN_SHORTCUT_FALLBACK })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ ...WIN_TASK, ok: true, applied_live: true }),
      });
    vi.stubGlobal("fetch", fetchMock);
    render(<AppSettingsGroup />);

    const button = await waitFor(() => screen.getByText("Enable instant start"));
    fireEvent.click(button);

    // Clicking re-applies enabled=true so Windows registers the scheduled task.
    await waitFor(() => {
      const putCall = fetchMock.mock.calls.find(([, opts]) => opts?.method === "PUT");
      expect(putCall).toBeTruthy();
      expect(JSON.parse(putCall?.[1]?.body as string)).toMatchObject({ enabled: true });
    });
  });

  it("shows the active state and no upgrade button once the task is registered", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({ ok: true, json: async () => WIN_TASK }),
    );
    render(<AppSettingsGroup />);

    await waitFor(() => expect(screen.getByText(/instant start is active/i)).toBeTruthy());
    expect(screen.queryByText("Enable instant start")).toBeNull();
  });

  it("PUTs the new state when the toggle is flipped off", async () => {
    const fetchMock = vi
      .fn()
      // initial GET
      .mockResolvedValueOnce({ ok: true, json: async () => SUPPORTED_ON })
      // PUT after toggle
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          ...SUPPORTED_ON,
          ok: true,
          enabled: false,
          installed: false,
          applied_live: true,
          persisted: true,
          restart_required: false,
        }),
      });
    vi.stubGlobal("fetch", fetchMock);
    render(<AppSettingsGroup />);

    const sw = await waitFor(() => screen.getByRole("switch", { name: "Launch app at login" }));
    fireEvent.click(sw);

    await waitFor(() => {
      const putCall = fetchMock.mock.calls.find(
        ([, opts]) => opts?.method === "PUT",
      );
      expect(putCall).toBeTruthy();
      expect(putCall?.[0]).toBe("/api/settings/autostart");
      expect(JSON.parse(putCall?.[1]?.body as string)).toMatchObject({
        enabled: false,
        persist: true,
      });
    });
  });

  it("keeps the look picker while background-server switches and tour replay run on defaults", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({ ok: true, json: async () => SUPPORTED_ON }),
    );
    render(<AppSettingsGroup />);

    await waitFor(() => {
      expect(screen.getByRole("switch", { name: "Launch app at login" })).toBeTruthy();
    });
    expect(screen.getByTestId("look-picker")).toBeTruthy();
    expect(screen.queryByTestId("settings-replay-tour")).toBeNull();
    expect(screen.queryByRole("switch", { name: "Independent agent server" })).toBeNull();
  });

  it("renders the Keep computer awake toggle and PUTs /api/settings/keep-awake", async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string, opts?: RequestInit) => {
      if (url === "/api/settings/keep-awake" && opts?.method === "PUT") {
        return {
          ok: true,
          json: async () => ({
            ok: true,
            persisted: true,
            enabled: true,
            supported: true,
            active: false,
            active_leases: 0,
            platform: "win32",
            mechanism: "set_thread_execution_state",
          }),
        };
      }
      if (url === "/api/settings/keep-awake") {
        return {
          ok: true,
          json: async () => ({
            enabled: false,
            supported: true,
            active: false,
            active_leases: 0,
            platform: "win32",
            mechanism: "set_thread_execution_state",
          }),
        };
      }
      return { ok: true, json: async () => SUPPORTED_ON };
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<AppSettingsGroup />);

    const sw = await waitFor(() =>
      screen.getByRole("switch", { name: "Keep computer awake during runs" }),
    );
    await waitFor(() => expect(sw.hasAttribute("disabled")).toBe(false));
    fireEvent.click(sw);

    await waitFor(() => {
      const putCall = fetchMock.mock.calls.find(
        ([u, opts]) => u === "/api/settings/keep-awake" && opts?.method === "PUT",
      );
      expect(putCall).toBeTruthy();
      expect(JSON.parse(putCall?.[1]?.body as string)).toMatchObject({
        enabled: true,
        persist: true,
      });
    });
  });
});
