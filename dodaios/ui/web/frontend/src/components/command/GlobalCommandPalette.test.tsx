import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  GlobalCommandPalette,
  useCommandPaletteStore,
} from "@/components/command/GlobalCommandPalette";
import { useCommandPaletteHotkey } from "@/components/command/useCommandPaletteHotkey";
import { KeybindingsSettingsSection } from "@/views/settings/KeybindingsSettingsSection";
import { useEventStore } from "@/store/events";
import { useKeybindingsStore } from "@/store/keybindings";

const MOCK_PANES = {
  panes: [
    {
      workspace_id: "ws-1",
      workspace_name: "dodaios-core",
      name: "pane-1",
      key: "mika",
      display_name: "Mika",
      recap: "Fix command palette focus",
      last_prompt: "Wire Cmd+K",
      archived: false,
    },
  ],
};

const MOCK_PROJECTS = {
  projects: [
    {
      id: "proj-1",
      name: "Personal Jarvis",
      workspaces: [
        {
          id: "ws-1",
          name: "dodaios-core",
          folder: "/repo/dodaios",
          branch: "main",
          status: "open",
          last_active_at: 1000,
        },
      ],
    },
  ],
};

vi.mock("@/lib/agenticIdeApi", () => ({
  fetchWorkspacePanes: vi.fn(async () => MOCK_PANES),
  fetchIdeProjects: vi.fn(async () => MOCK_PROJECTS),
}));

vi.mock("@/components/agentic/threads/openCodingThread", () => ({
  showCodingGrid: vi.fn(),
}));

function pressWindow(init: KeyboardEventInit) {
  act(() => {
    window.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, cancelable: true, ...init }));
  });
}

function CommandPaletteHarness() {
  useCommandPaletteHotkey();
  return <GlobalCommandPalette />;
}

describe("GlobalCommandPalette", () => {
  beforeEach(() => {
    useCommandPaletteStore.setState({ open: false, initialQuery: "" });
    useKeybindingsStore.setState({ overrides: {}, loaded: true, loading: false, error: null });
    useEventStore.getState().setActiveSection("chats");
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ overrides: {} }), { status: 200 })),
    );
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("opens on Ctrl+K, closes on Escape, and ignores Ctrl+B", () => {
    render(<CommandPaletteHarness />);
    expect(screen.queryByTestId("global-command-palette")).toBeNull();

    // Ctrl+B (tmux leader) must NOT open the command palette.
    pressWindow({ key: "b", code: "KeyB", ctrlKey: true });
    expect(screen.queryByTestId("global-command-palette")).toBeNull();

    // Ctrl+K opens the palette.
    pressWindow({ key: "k", code: "KeyK", ctrlKey: true });
    expect(screen.getByTestId("global-command-palette")).toBeTruthy();

    // Escape closes the palette.
    const dialog = screen.getByTestId("global-command-palette");
    fireEvent.keyDown(dialog, { key: "Escape", code: "Escape" });
    expect(screen.queryByTestId("global-command-palette")).toBeNull();
  });

  it("filters strictly to commands/actions when query starts with '>'", async () => {
    render(<CommandPaletteHarness />);
    pressWindow({ key: "k", code: "KeyK", ctrlKey: true });

    // Wait for lazy threads & projects to populate.
    await screen.findByTestId("palette-item-thread:ws-1:pane-1");
    expect(screen.getByTestId("palette-item-project:ws-1")).toBeTruthy();
    expect(screen.getByTestId("palette-item-view:memory")).toBeTruthy();

    const input = screen.getByTestId("global-command-palette-input");
    fireEvent.change(input, { target: { value: ">" } });

    expect(screen.getByTestId("global-command-palette-mode-badge")).toBeTruthy();
    expect(screen.getByTestId("palette-item-action:new-chat")).toBeTruthy();
    expect(screen.queryByTestId("palette-item-thread:ws-1:pane-1")).toBeNull();
    expect(screen.queryByTestId("palette-item-project:ws-1")).toBeNull();
    expect(screen.queryByTestId("palette-item-view:memory")).toBeNull();
  });

  it("supports keyboard navigation (ArrowDown/ArrowUp/Enter) and renders kbd badges", async () => {
    render(<CommandPaletteHarness />);
    pressWindow({ key: "k", code: "KeyK", ctrlKey: true });

    const dialog = screen.getByTestId("global-command-palette");
    const first = screen.getByTestId("palette-item-action:new-chat");
    expect(first.getAttribute("data-active")).toBe("true");
    // Visual <kbd> shortcut badge is rendered inside the action row.
    expect(first.querySelectorAll("kbd").length).toBeGreaterThan(0);

    // Move down twice: action:new-chat -> action:open-ide -> action:open-settings
    fireEvent.keyDown(dialog, { key: "ArrowDown", code: "ArrowDown" });
    fireEvent.keyDown(dialog, { key: "ArrowDown", code: "ArrowDown" });
    expect(screen.getByTestId("palette-item-action:open-settings").getAttribute("data-active")).toBe("true");

    // Press Enter to execute Open Settings and close the palette.
    fireEvent.keyDown(dialog, { key: "Enter", code: "Enter" });
    expect(useEventStore.getState().activeSection).toBe("settings");
    expect(screen.queryByTestId("global-command-palette")).toBeNull();
  });

  it("honors custom keybinding override for command_palette", () => {
    useKeybindingsStore.setState({
      overrides: { command_palette: "ctrl+shift+p" },
      loaded: true,
      loading: false,
      error: null,
    });
    render(<CommandPaletteHarness />);

    // Default Ctrl+K no longer opens when overridden.
    pressWindow({ key: "k", code: "KeyK", ctrlKey: true });
    expect(screen.queryByTestId("global-command-palette")).toBeNull();

    // Custom Ctrl+Shift+P opens it.
    pressWindow({ key: "P", code: "KeyP", ctrlKey: true, shiftKey: true });
    expect(screen.getByTestId("global-command-palette")).toBeTruthy();
  });
});

describe("KeybindingsSettingsSection", () => {
  beforeEach(() => {
    useKeybindingsStore.setState({ overrides: {}, loaded: true, loading: false, error: null });
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("records a custom override and resets it to default via /api/settings/keybindings", async () => {
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      const parsed = init?.body ? JSON.parse(init.body as string) : { overrides: {} };
      return new Response(JSON.stringify({ ok: true, overrides: parsed.overrides }), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<KeybindingsSettingsSection />);
    expect(screen.getByTestId("keybindings-settings-section")).toBeTruthy();

    fireEvent.click(screen.getByTestId("keybinding-record-command_palette"));
    expect(screen.getByTestId("keybinding-listening-command_palette")).toBeTruthy();

    pressWindow({ key: "p", code: "KeyP", ctrlKey: true, shiftKey: true });

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/settings/keybindings",
        expect.objectContaining({ method: "PUT" }),
      );
    });
    expect(useKeybindingsStore.getState().overrides.command_palette).toBe("ctrl+shift+p");

    // Reset back to default.
    fireEvent.click(screen.getByTestId("keybinding-reset-command_palette"));
    await waitFor(() => {
      expect(useKeybindingsStore.getState().overrides.command_palette).toBeUndefined();
    });
  });
});
