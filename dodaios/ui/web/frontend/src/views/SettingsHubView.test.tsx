import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import type { SectionHealth } from "@/hooks/useProviders";

const mockState = {
  activeSection: "settings" as string,
  solo: false,
  setActiveSection: vi.fn(),
};

const mockHealth: Record<string, SectionHealth> = {};

// Stub every tab — the hub is a thin shell; what matters is WHICH tab it
// renders for an active id, not the tabs' own behaviour.
function stub(testid: string) {
  return () => <div data-testid={testid}>{testid}</div>;
}

let SettingsHubDialog: typeof import("@/views/SettingsHubView").SettingsHubDialog;
let HubView: typeof import("@/views/SettingsHubView").SettingsHubView;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/store/events", () => ({
    useEventStore: (selector: (s: typeof mockState) => unknown) => selector(mockState),
  }));

  vi.doMock("@/i18n", () => ({
    // Identity translator: labels resolve to their keys (or the English
    // fallback where the nav item defines one), so assertions match keys.
    useT: () => (key: string) => key,
    useUiLanguage: () => "en",
  }));

  vi.doMock("@/hooks/useProviders", async (importOriginal) => {
    const actual = await importOriginal<typeof import("@/hooks/useProviders")>();
    return {
      ...actual,
      useSectionHealth: () => ({ health: mockHealth, reload: vi.fn() }),
    };
  });

  // ViewHeader lives in ChatsView, which drags in the whole chat surface. The
  // hub only needs the header's shape, so stub it. `right` must pass through:
  // the hub's search box lives in that slot.
  vi.doMock("@/views/ChatsView", () => ({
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

  vi.doMock("@/views/SettingsView", () => ({
    SettingsView: ({ searchTarget, sections, title }: { searchTarget?: string; sections?: readonly string[]; title?: string }) => (
      <div
        data-testid="TAB_SETTINGS"
        data-search-target={searchTarget}
        data-sections={sections?.join(",") ?? "all"}
        data-title={title ?? ""}
      />
    ),
  }));
  vi.doMock("@/views/ProfileView", () => ({ ProfileView: stub("TAB_PROFILE") }));
  vi.doMock("@/views/AssistantProfileView", () => ({
    AssistantProfileView: stub("TAB_INSTRUCTIONS"),
  }));
  vi.doMock("@/views/socials/SocialsView", () => ({ SocialsView: stub("TAB_SOCIALS") }));
  vi.doMock("@/views/ApiKeysView", () => ({ ApiKeysView: stub("TAB_APIKEYS") }));
  vi.doMock("@/views/TelephonyView", () => ({
    TelephonySetupView: stub("TAB_TELEPHONY_SETUP"),
  }));
  vi.doMock("@/views/ComputersView", () => ({ ComputersView: stub("TAB_COMPUTERS") }));
  vi.doMock("@/views/PetsView", () => ({ PetsView: stub("TAB_PETS") }));
  vi.doMock("@/views/CostsView", () => ({ CostsView: stub("TAB_COSTS") }));
  vi.doMock("@/views/NotificationsView", () => ({ NotificationsView: stub("TAB_NOTIFICATIONS") }));
  vi.doMock("@/views/ShortcutsView", () => ({ ShortcutsView: stub("TAB_SHORTCUTS") }));
  vi.doMock("@/views/TrustView", () => ({ TrustView: stub("TAB_TRUST") }));
  vi.doMock("@/views/feedback/FeedbackView", () => ({
    FeedbackView: stub("TAB_FEEDBACK"),
  }));

  ({ SettingsHubDialog, SettingsHubView: HubView } = await import("@/views/SettingsHubView"));
});

afterAll(() => {
  vi.doUnmock("@/store/events");
  vi.doUnmock("@/i18n");
  vi.doUnmock("@/hooks/useProviders");
  vi.doUnmock("@/views/ChatsView");
  vi.doUnmock("@/views/SettingsView");
  vi.doUnmock("@/views/ProfileView");
  vi.doUnmock("@/views/AssistantProfileView");
  vi.doUnmock("@/views/socials/SocialsView");
  vi.doUnmock("@/views/ApiKeysView");
  vi.doUnmock("@/views/TelephonyView");
  vi.doUnmock("@/views/ComputersView");
  vi.doUnmock("@/views/PetsView");
  vi.doUnmock("@/views/CostsView");
  vi.doUnmock("@/views/NotificationsView");
  vi.doUnmock("@/views/ShortcutsView");
  vi.doUnmock("@/views/TrustView");
  vi.doUnmock("@/views/feedback/FeedbackView");
  vi.resetModules();
});

const SettingsHubView = () => <HubView />;

const NAV_IDS = [
  "profile",
  "notifications",
  "costs",
  "shortcuts",
  "apikeys",
  "computers",
  "agent-instructions",
  "pets",
  "trust",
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
    expect(screen.getByTestId("settings-hub-sidebar").className).toContain("jarvis-nav-surface");
    expect(screen.getByTestId("settings-hub-content").parentElement?.className).toContain("jarvis-sheet");
    // The caption's back arrow leaves the page; the nav has no row for it.
    expect(screen.queryByTestId("settings-hub-close")).toBeNull();
    expect(screen.queryByText("settings_hub.back_to_app")).toBeNull();
  });

  it("starts below the window caption so its controls stay visible", async () => {
    render(<SettingsHubDialog onClose={vi.fn()} />);
    const dialog = await screen.findByTestId("settings-hub-dialog");
    expect(dialog.className).toContain("top-8");
    expect(dialog.className).not.toContain("inset-0");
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
      "designs",
      "phone",
      "appshots",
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
  it.each([
    ["settings", "TAB_SETTINGS"],
    ["profile", "TAB_PROFILE"],
    ["agent-instructions", "TAB_INSTRUCTIONS"],
    ["socials", "TAB_SOCIALS"],
    ["apikeys", "TAB_APIKEYS"],
    ["computers", "TAB_COMPUTERS"],
    ["pets", "TAB_PETS"],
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

describe("SettingsHubView three groups", () => {
  it("shows only You, Voice, and Assistant groups", async () => {
    render(<SettingsHubView />);
    await screen.findByTestId("TAB_SETTINGS");
    for (const id of ["you", "voice", "agents"]) {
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
