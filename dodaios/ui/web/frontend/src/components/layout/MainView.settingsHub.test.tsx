import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { SectionId } from "@/store/events";

let MainView: typeof import("./MainView").MainView;
let useEventStore: typeof import("@/store/events").useEventStore;

beforeAll(async () => {
  vi.resetModules();
  // The hub's own tab behaviour is covered by SettingsHubView.test — here only
  // the ROUTING matters: every hub id must mount the hub as a dialog over the
  // last regular section, and nothing else may.
  vi.doMock("@/views/ChatsSurface", () => ({
    ChatsSurface: () => <div data-testid="chats-surface" />,
  }));
  vi.doMock("@/views/SettingsHubView", () => ({
    SettingsHubView: () => <div data-testid="standalone-settings" />,
    SettingsHubDialog: ({ onClose }: { onClose: () => void }) => (
      <button type="button" data-testid="settings-hub" onClick={onClose}>close</button>
    ),
  }));
  ({ MainView } = await import("./MainView"));
  ({ useEventStore } = await import("@/store/events"));
});

afterAll(() => {
  vi.doUnmock("@/views/ChatsSurface");
  vi.doUnmock("@/views/SettingsHubView");
  vi.resetModules();
});

beforeEach(() => {
  useEventStore.setState({ activeSection: "chats", solo: false });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("MainView — every settings-hub id mounts the hub", () => {
  it("renders only the settings hub in its own window", async () => {
    useEventStore.setState({ activeSection: "profile", solo: true });
    render(<MainView />);
    expect(await screen.findByTestId("standalone-settings")).toBeTruthy();
    expect(screen.queryByTestId("chats-surface")).toBeNull();
    expect(screen.queryByTestId("settings-hub")).toBeNull();
  });

  it.each([
    "settings",
    "taskbar",
    "languages",
    "profile",
    "agent-instructions",
    "socials",
    "apikeys",
    "telephony",
    "telephony-setup",
    "costs",
    "feedback",
    // The former Voice tab for the dictation keys opens Keyboard shortcuts.
    "voice-shortcuts",
  ] as SectionId[])("routes %s to the Settings hub", async (activeSection) => {
    useEventStore.setState({ activeSection });
    render(<MainView />);

    expect(await screen.findByTestId("settings-hub")).toBeTruthy();
    // The section behind the dialog stays on screen.
    expect(screen.getByTestId("chats-surface")).toBeTruthy();
  });

  it("closes back to the section it was opened from", async () => {
    useEventStore.setState({ activeSection: "chats" });
    render(<MainView />);
    act(() => useEventStore.setState({ activeSection: "apikeys" }));
    fireEvent.click(await screen.findByTestId("settings-hub"));
    expect(useEventStore.getState().activeSection).toBe("chats");
  });

  it("keeps non-hub sections on their own views", async () => {
    useEventStore.setState({ activeSection: "chats" });
    render(<MainView />);

    expect(await screen.findByTestId("chats-surface")).toBeTruthy();
    expect(screen.queryByTestId("settings-hub")).toBeNull();
  });
});
