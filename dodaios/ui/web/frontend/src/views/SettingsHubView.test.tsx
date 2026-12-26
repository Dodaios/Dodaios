import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import type { SectionHealth } from "@/hooks/useProviders";

// Mutable mock store state — hoisted so the vi.mock factories below can close
// over it. Each test sets `activeSection` before rendering and inspects the
// `setActiveSection` spy.
const { mockState } = vi.hoisted(() => ({
  mockState: {
    activeSection: "settings" as string,
    solo: false,
    setActiveSection: vi.fn(),
  },
}));

const { mockHealth } = vi.hoisted(() => ({
  mockHealth: {} as Record<string, SectionHealth>,
}));

vi.mock("@/store/events", () => ({
  useEventStore: (selector: (s: typeof mockState) => unknown) => selector(mockState),
}));

vi.mock("@/i18n", () => ({
  // Identity translator: labels resolve to their keys (or the English
  // fallback where the nav item defines one), so assertions match keys.
  useT: () => (key: string) => key,
  useUiLanguage: () => "en",
}));

vi.mock("@/hooks/useProviders", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/hooks/useProviders")>();
  return {
    ...actual,
    useSectionHealth: () => ({ health: mockHealth, reload: vi.fn() }),
  };
});

// ViewHeader lives in ChatsView, which drags in the whole chat surface. The
// hub only needs the header's shape, so stub it. `right` must pass through:
// the hub's search box lives in that slot.
vi.mock("@/views/ChatsView", () => ({
  ViewHeader: ({
    title,
    subtitle,
    right,
  }: {
    title: string;
    subtitle?: string;
    right?: ReactNode;
  }) => (
    <header data-testid="view-header">
      <span data-testid="view-header-title">{title}</span>
      <span data-testid="view-header-subtitle">{subtitle}</span>
      {right}
    </header>
  ),
}));

// Stub every tab — the hub is a thin shell; what matters is WHICH tab it
// renders for an active id, not the tabs' own behaviour.
function stub(testid: string) {
  return () => <div data-testid={testid}>{testid}</div>;
}

vi.mock("@/views/SettingsView", () => ({
  SettingsView: ({ searchTarget, sections, title }: { searchTarget?: string; sections?: readonly string[]; title?: string }) => (
    <div
      data-testid="TAB_SETTINGS"
      data-search-target={searchTarget}
      data-sections={sections?.join(",") ?? "all"}
      data-title={title ?? ""}
    />
  ),
}));
vi.mock("@/views/ProfileView", () => ({ ProfileView: stub("TAB_PROFILE") }));
vi.mock("@/views/AssistantProfileView", () => ({
  AssistantProfileView: stub("TAB_INSTRUCTIONS"),
}));
vi.mock("@/views/socials/SocialsView", () => ({ SocialsView: stub("TAB_SOCIALS") }));
vi.mock("@/views/ApiKeysView", () => ({ ApiKeysView: stub("TAB_APIKEYS") }));
vi.mock("@/views/TelephonyView", () => ({
  TelephonySetupView: stub("TAB_TELEPHONY_SETUP"),
}));
vi.mock("@/views/ComputersView", () => ({ ComputersView: stub("TAB_COMPUTERS") }));
vi.mock("@/views/SubscriptionsView", () => ({ SubscriptionsView: stub("TAB_SUBSCRIPTIONS") }));
vi.mock("@/views/CostsView", () => ({ CostsView: stub("TAB_COSTS") }));
vi.mock("@/views/NotificationsView", () => ({ NotificationsView: stub("TAB_NOTIFICATIONS") }));
vi.mock("@/views/ShortcutsView", () => ({ ShortcutsView: stub("TAB_SHORTCUTS") }));
vi.mock("@/views/AppshotsView", () => ({
  AppshotsView: ({ recordingsOnly, onOpenRecordings }: { recordingsOnly: boolean; onOpenRecordings: () => void }) =>
    recordingsOnly ? <div data-testid="TAB_RECORDINGS" /> : <button data-testid="TAB_APPSHOTS" onClick={onOpenRecordings} />,
}));
vi.mock("@/views/TrustView", () => ({ TrustView: stub("TAB_TRUST") }));
vi.mock("@/views/feedback/FeedbackView", () => ({
  FeedbackView: stub("TAB_FEEDBACK"),
}));
vi.mock("@/views/settings/SettingsPluginsTab", () => ({
  SettingsPluginsTab: stub("TAB_PLUGINS"),
}));

import { SettingsHubDialog, SettingsHubView as HubView } from "@/views/SettingsHubView";

const SettingsHubView = () => <HubView />;

const NAV_IDS = [
  "profile",
  "notifications",
  "costs",
  "shortcuts",
  "appshots",
  "recordings",
  "apikeys",
  "subscriptions",
  "computers",
  "agent-instructions",
  "trust",
  "plugins",
] as const;

beforeEach(() => {
  mockState.activeSection = "settings";
  mockState.setActiveSection = vi.fn();
  for (const key of Object.keys(mockHealth)) delete mockHealth[key];
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("SettingsHubView header and navigation", () => {
  it("separates the navigation from the content and opens with the heading", async () => {
    render(<HubView />);
    await screen.findByTestId("TAB_SETTINGS");
    expect(screen.getByTestId("settings-hub-sidebar")).toBeTruthy();
    expect(screen.getByTestId("settings-hub-content")).toBeTruthy();
    expect(screen.queryByTestId("settings-hub-close")).toBeNull();
    expect(screen.queryByText("settings_hub.back_to_app")).toBeNull();
  });

  it("renders as a centered floating overlay modal below the window caption with backdrop and close button", async () => {
    const onClose = vi.fn();
    render(<SettingsHubDialog onClose={onClose} />);
    const shell = await screen.findByTestId("settings-hub-dialog-shell");
    const backdrop = screen.getByTestId("settings-hub-dialog-backdrop");
    const dialog = screen.getByTestId("settings-hub-dialog");
    expect(shell.className).toContain("top-8");
    expect(backdrop.className).toContain("top-8");
    expect(dialog.className).not.toContain("inset-0");
    expect(dialog.className).toContain("rounded-2xl");
    fireEvent.click(screen.getByTestId("settings-hub-close"));
    expect(onClose).toHaveBeenCalledOnce();
  });

  it("opens Plugins directly inside the Settings modal when clicked in the left rail", async () => {
    render(<SettingsHubDialog onClose={vi.fn()} />);
    await screen.findByTestId("TAB_SETTINGS");
    fireEvent.click(screen.getByTestId("settings-hub-nav-plugins"));
    expect(await screen.findByTestId("TAB_PLUGINS")).toBeTruthy();
    expect(
      screen.getByTestId("settings-hub-nav-plugins").getAttribute("aria-current"),
    ).toBe("page");
    expect(mockState.setActiveSection).not.toHaveBeenCalledWith("plugins");
  });

  it("opens as a named dialog that Escape closes", async () => {
    const onClose = vi.fn();
    render(<SettingsHubDialog onClose={onClose} />);
    const dialog = await screen.findByRole("dialog", { name: "nav.settings" });
    expect(dialog.getAttribute("data-testid")).toBe("settings-hub-dialog");
    expect(screen.getByPlaceholderText("settings_hub.search_placeholder")).toBeTruthy();
    await screen.findByTestId("TAB_SETTINGS");
    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(onClose).toHaveBeenCalledOnce();
  });

  it("clears a filled search on Escape before closing", async () => {
    const onClose = vi.fn();
    render(<SettingsHubDialog onClose={onClose} />);
    await screen.findByTestId("TAB_SETTINGS");
    const search = screen.getByTestId("settings-hub-search");
    fireEvent.change(search, { target: { value: "wall" } });
    fireEvent.keyDown(search, { key: "Escape" });
    expect((search as HTMLInputElement).value).toBe("");
    expect(onClose).not.toHaveBeenCalled();
  });

  it("lists every essential entry in the left navigation", async () => {
    render(<SettingsHubView />);

    for (const id of NAV_IDS) {
      expect(screen.getByTestId(`settings-hub-nav-${id}`)).toBeTruthy();
    }
    await screen.findByTestId("TAB_SETTINGS");
  });

  it("omits non-essential tabs, the whole General page, and external page links", async () => {
    render(<SettingsHubView />);

    await screen.findByTestId("TAB_SETTINGS");
    for (const omitted of [
      "settings",
      "socials",
      "pets",
      "designs",
      "phone",
      "feedback",
      "page-behavior",
      "link-dictation",
      "link-plugins",
      "link-visualization",
      "link-marketplace",
    ]) {
      expect(screen.queryByTestId(`settings-hub-nav-${omitted}`)).toBeNull();
    }
    const memoryLink = screen.getByTestId("settings-hub-nav-link-memory");
    fireEvent.click(memoryLink);
    expect(mockState.setActiveSection).toHaveBeenCalledWith("memory");
  });

  it("marks the active entry current", async () => {
    mockState.activeSection = "notifications";
    render(<SettingsHubView />);

    await screen.findByTestId("TAB_NOTIFICATIONS");
    expect(
      screen.getByTestId("settings-hub-nav-notifications").getAttribute("aria-current"),
    ).toBe("page");
    expect(
      screen.getByTestId("settings-hub-nav-page-language").getAttribute("aria-current"),
    ).toBeNull();
  });

  it("navigates when a nav entry is clicked", async () => {
    mockState.activeSection = "settings";
    render(<SettingsHubView />);
    await screen.findByTestId("TAB_SETTINGS");

    fireEvent.click(screen.getByTestId("settings-hub-nav-notifications"));
    expect(mockState.setActiveSection).toHaveBeenCalledWith("notifications");
  });
});

describe("SettingsHubView tab resolution", () => {
  it("opens a recordings deep link in the existing capture window", async () => {
    mockState.activeSection = "appshots";
    const original = window.location.href;
    try {
      window.history.replaceState(null, "", "/?view=appshots&solo=1&window=settings&tab=recordings");
      render(<SettingsHubView />);
      expect(await screen.findByTestId("TAB_RECORDINGS")).toBeTruthy();
      expect(screen.getByTestId("settings-hub-nav-recordings").getAttribute("aria-current")).toBe("page");
    } finally {
      window.history.replaceState(null, "", original);
    }
  });

  it("switches between screenshots and recordings inside the same Settings window", async () => {
    mockState.activeSection = "appshots";
    render(<SettingsHubView />);
    const shots = screen.getByTestId("settings-hub-nav-appshots");
    const videos = screen.getByTestId("settings-hub-nav-recordings");
    expect(shots.getAttribute("aria-current")).toBe("page");
    fireEvent.click(await screen.findByTestId("TAB_APPSHOTS"));
    expect(await screen.findByTestId("TAB_RECORDINGS")).toBeTruthy();
    expect(videos.getAttribute("aria-current")).toBe("page");
    fireEvent.click(shots);
    expect(await screen.findByTestId("TAB_APPSHOTS")).toBeTruthy();
    fireEvent.click(videos);
    expect(mockState.setActiveSection).toHaveBeenLastCalledWith("appshots");
    expect(await screen.findByTestId("TAB_RECORDINGS")).toBeTruthy();
    expect(shots.getAttribute("aria-current")).toBeNull();
  });

  it.each([
    ["settings", "TAB_SETTINGS"],
    ["profile", "TAB_PROFILE"],
    ["agent-instructions", "TAB_INSTRUCTIONS"],
    ["socials", "TAB_SOCIALS"],
    ["apikeys", "TAB_APIKEYS"],
    ["computers", "TAB_COMPUTERS"],
    ["subscriptions", "TAB_SUBSCRIPTIONS"],
    ["costs", "TAB_COSTS"],
    ["feedback", "TAB_FEEDBACK"],
    // Merged-in ids land on the tab hosting their content.
    ["taskbar", "TAB_SETTINGS"],
    ["languages", "TAB_SETTINGS"],
    ["telephony", "TAB_APIKEYS"],
    ["telephony-setup", "TAB_TELEPHONY_SETUP"],
  ])("shows %s on the right tab", async (section, tab) => {
    mockState.activeSection = section;
    render(<SettingsHubView />);

    expect(await screen.findByTestId(tab)).toBeTruthy();
  });

  it("highlights API Keys while the telephony setup page is open", async () => {
    mockState.activeSection = "telephony-setup";
    render(<SettingsHubView />);

    await screen.findByTestId("TAB_TELEPHONY_SETUP");
    expect(
      screen.getByTestId("settings-hub-nav-apikeys").getAttribute("aria-current"),
    ).toBe("page");
  });

  it("lists neither Local models nor Contacts", async () => {
    render(<SettingsHubView />);
    await screen.findByTestId("TAB_SETTINGS");

    expect(screen.queryByTestId("settings-hub-nav-local-models")).toBeNull();
    expect(screen.queryByTestId("settings-hub-nav-contacts")).toBeNull();
  });

  it("falls back to Settings for an unexpected section id", async () => {
    mockState.activeSection = "chats";
    render(<SettingsHubView />);

    expect(await screen.findByTestId("TAB_SETTINGS")).toBeTruthy();
  });
});

describe("SettingsHubView search", () => {
  it("takes a recording quality search result directly to the video controls", async () => {
    mockState.activeSection = "appshots";
    render(<SettingsHubView />);
    await screen.findByTestId("TAB_APPSHOTS");
    fireEvent.change(screen.getByTestId("settings-hub-search"), { target: { value: "Video bitrate" } });
    fireEvent.click(screen.getByTestId("settings-hub-page-recordings"));
    expect(await screen.findByTestId("TAB_RECORDINGS")).toBeTruthy();
  });

  it("finds a field on another visible Settings page", async () => {
    render(<SettingsHubView />);
    await screen.findByTestId("TAB_SETTINGS");
    fireEvent.change(screen.getByPlaceholderText("settings_hub.search_placeholder"), {
      target: { value: "Quiet hours" },
    });
    fireEvent.click(screen.getByTestId("settings-hub-page-notifications"));
    expect(mockState.setActiveSection).toHaveBeenCalledWith("notifications");
  });

  it("finds an option inside Settings and opens its group", async () => {
    render(<SettingsHubView />);
    await screen.findByTestId("TAB_SETTINGS");

    fireEvent.change(screen.getByPlaceholderText("settings_hub.search_placeholder"), {
      target: { value: "Microphone" },
    });
    fireEvent.click(screen.getByTestId("settings-hub-option-audio-devices"));

    expect(mockState.setActiveSection).toHaveBeenCalledWith("settings");
    expect(screen.getByTestId("TAB_SETTINGS").getAttribute("data-search-target"))
      .toBe("audio-devices");
  });

  it("reports when neither pages nor options match", async () => {
    render(<SettingsHubView />);
    await screen.findByTestId("TAB_SETTINGS");
    fireEvent.change(screen.getByPlaceholderText("settings_hub.search_placeholder"), {
      target: { value: "zzz-unmatched-setting" },
    });
    expect(screen.getByRole("status").textContent).toBe("settings_hub.no_results");
  });

  it("filters the nav entries by label", async () => {
    mockState.activeSection = "settings";
    render(<SettingsHubView />);
    await screen.findByTestId("TAB_SETTINGS");

    fireEvent.change(screen.getByPlaceholderText("settings_hub.search_placeholder"), {
      target: { value: "notifications" },
    });

    expect(screen.getByTestId("settings-hub-nav-notifications")).toBeTruthy();
    expect(screen.queryByTestId("settings-hub-nav-profile")).toBeNull();
    expect(screen.queryByTestId("settings-hub-nav-apikeys")).toBeNull();
  });

  it("shows everything again once the search is cleared", async () => {
    render(<SettingsHubView />);
    await screen.findByTestId("TAB_SETTINGS");

    const search = screen.getByPlaceholderText("settings_hub.search_placeholder");
    fireEvent.change(search, { target: { value: "wall" } });
    expect(screen.queryByTestId("settings-hub-nav-profile")).toBeNull();
    fireEvent.change(search, { target: { value: "" } });
    for (const id of NAV_IDS) {
      expect(screen.getByTestId(`settings-hub-nav-${id}`)).toBeTruthy();
    }
  });
});

describe("SettingsHubView health signals", () => {
  it("carries the API-Keys alert dot on a provider error", async () => {
    mockHealth.realtime = {
      status: "error",
      reason: "rate_limited",
      detail: "Gemini Live: rate limited",
      subject_id: "gemini-live",
    };
    render(<SettingsHubView />);
    await screen.findByTestId("TAB_SETTINGS");

    expect(screen.getByTestId("settings-hub-alert-apikeys")).toBeTruthy();
  });

  it("stays calm when nothing is broken", async () => {
    render(<SettingsHubView />);
    await screen.findByTestId("TAB_SETTINGS");

    expect(screen.queryByTestId("settings-hub-alert-apikeys")).toBeNull();
  });
});

describe("SettingsHubView groups", () => {
  it("shows You, Voice, Assistant, and Extensions groups", async () => {
    render(<SettingsHubView />);
    await screen.findByTestId("TAB_SETTINGS");
    for (const id of ["you", "voice", "agents", "extensions"]) {
      expect(screen.getByTestId(`settings-hub-group-${id}`)).toBeTruthy();
    }
    for (const removed of ["connections", "tools", "advanced"]) {
      expect(screen.queryByTestId(`settings-hub-group-${removed}`)).toBeNull();
    }
  });

  it("opens a slice of the General page and highlights it", async () => {
    render(<SettingsHubView />);
    await screen.findByTestId("TAB_SETTINGS");
    fireEvent.click(screen.getByTestId("settings-hub-nav-page-voice"));

    expect(mockState.setActiveSection).toHaveBeenCalledWith("settings");
    const tab = screen.getByTestId("TAB_SETTINGS");
    expect(tab.getAttribute("data-sections")).toBe("voice,wake-word");
    expect(tab.getAttribute("data-title")).toBe("design.settings.voice_wake");
    expect(screen.getByTestId("settings-hub-nav-page-voice").getAttribute("aria-current")).toBe("page");
    expect(screen.getByTestId("settings-hub-nav-page-language").getAttribute("aria-current")).toBeNull();
  });

  it("never shows the whole General page: a bare settings link opens the first slice", async () => {
    render(<SettingsHubView />);
    const tab = await screen.findByTestId("TAB_SETTINGS");
    expect(tab.getAttribute("data-sections")).toBe("languages,app");
    expect(tab.getAttribute("data-title")).toBe("design.settings.language_app");
    expect(screen.getByTestId("settings-hub-nav-page-language").getAttribute("aria-current")).toBe("page");
  });

  it("lands a search hit on the slice that holds it", async () => {
    render(<SettingsHubView />);
    await screen.findByTestId("TAB_SETTINGS");
    fireEvent.click(screen.getByTestId("settings-hub-nav-page-language"));
    fireEvent.change(screen.getByPlaceholderText("settings_hub.search_placeholder"), {
      target: { value: "Microphone" },
    });
    fireEvent.click(screen.getByTestId("settings-hub-option-audio-devices"));
    const tab = screen.getByTestId("TAB_SETTINGS");
    expect(tab.getAttribute("data-sections")).toBe("voice,wake-word");
    expect(tab.getAttribute("data-search-target")).toBe("audio-devices");
    expect(screen.getByTestId("settings-hub-nav-page-voice").getAttribute("aria-current")).toBe("page");
  });

  it("finds no setting that no page shows any more", async () => {
    render(<SettingsHubView />);
    await screen.findByTestId("TAB_SETTINGS");
    const search = screen.getByPlaceholderText("settings_hub.search_placeholder");
    // Rows that left the General page must not come back as hits.
    for (const gone of ["Privacy Mode", "Project Scope", "Safety Whitelist", "shared key proxy", "Self-building", "Independent agent server"]) {
      fireEvent.change(search, { target: { value: gone } });
      expect(screen.queryByTestId("settings-hub-option-results")).toBeNull();
    }
    // The Control Key is set on the API Keys page, so the hit leads there.
    fireEvent.change(search, { target: { value: "Control Key" } });
    expect(screen.queryByTestId("settings-hub-option-app")).toBeNull();
    expect(screen.getByTestId("settings-hub-page-apikeys")).toBeTruthy();
  });

  it("opens the language slice for the languages deep link", async () => {
    mockState.activeSection = "languages";
    render(<SettingsHubView />);
    const tab = await screen.findByTestId("TAB_SETTINGS");
    expect(tab.getAttribute("data-sections")).toBe("languages,app");
    expect(screen.getByTestId("settings-hub-nav-page-language").getAttribute("aria-current")).toBe("page");
  });
});
