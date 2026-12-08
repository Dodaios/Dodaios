import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, test, vi } from "vitest";

const overlayMock = { style: "jarvis_bar" as string | null };
const pluginAttentionMock = { needsReconnect: false };
const voiceModeMock = {
  value: {
    activeProvider: null as string | null,
    activeProviderLabel: null as string | null,
    activeModel: null as string | null,
    sessionActive: false,
    activeSessionProvider: "",
    activeSessionModel: "",
  },
};

let Sidebar: typeof import("@/components/layout/Sidebar").Sidebar;
let SIDEBAR_DEFAULT_WIDTH: typeof import("@/components/layout/Sidebar").SIDEBAR_DEFAULT_WIDTH;
let SIDEBAR_RAIL_AT_WIDTH: typeof import("@/components/layout/Sidebar").SIDEBAR_RAIL_AT_WIDTH;
let SIDEBAR_RAIL_WIDTH: typeof import("@/components/layout/Sidebar").SIDEBAR_RAIL_WIDTH;
let LISTED_NAV_GROUPS: typeof import("@/components/layout/navGroups").LISTED_NAV_GROUPS;
let NAV_FOOTER_ITEMS: typeof import("@/components/layout/navGroups").NAV_FOOTER_ITEMS;
let SETTINGS_HUB_IDS: typeof import("@/components/layout/navGroups").SETTINGS_HUB_IDS;
let HUB_GROUPS: typeof import("@/views/settings/hubNav").HUB_GROUPS;
let isSectionId: typeof import("@/store/events").isSectionId;
let useEventStore: typeof import("@/store/events").useEventStore;
let useAgentChatStore: typeof import("@/store/agentChat").useAgentChatStore;
let useHomeStore: typeof import("@/store/home").useHomeStore;
let useIdeChatStore: typeof import("@/store/ideChat").useIdeChatStore;
let useStatusLightStore: typeof import("@/components/layout/statusLightStore").useStatusLightStore;
let sectionPrefetch: typeof import("@/lib/sectionPrefetch").sectionPrefetch;
let SECTION_PREFETCH_DELAY_MS: typeof import("@/hooks/useSectionPrefetch").SECTION_PREFETCH_DELAY_MS;

beforeAll(async () => {
  vi.resetModules();
  // The list itself (threads, projects, terminals) has its own tests; here it is a
  // stand-in, so these stay about the sidebar around it and read no network.
  vi.doMock("@/components/agentic/LazyIdeProjectTree", () => ({
    LazyIdeProjectTree: () => <div data-testid="ide-thread-tree" />,
  }));
  // The sidebar header avatar must mirror the chosen on-screen display style:
  // the ghost mascot ONLY when the user explicitly picked "mascot"; the slim bar
  // for "jarvis_bar"/"none" and while the style is still loading (config null).
  // Mock the overlay-style hook so the test controls the style without a fetch.
  vi.doMock("@/hooks/useOverlayStyle", () => ({
    useOverlayStyle: () => ({
      config: overlayMock.style
        ? { style: overlayMock.style, options: ["jarvis_bar", "voice_orb", "none"] }
        : null,
      loading: false,
      error: null,
      refetch: () => {},
      saveStyle: () => {},
    }),
  }));
  // usePluginAttention polls /api/marketplace/plugins; mock it so the sidebar's
  // plugin reconnect dot is driven by the test, not a fetch.
  vi.doMock("@/hooks/usePluginAttention", () => ({
    usePluginAttention: () =>
      pluginAttentionMock.needsReconnect
        ? { count: 1, names: ["Cloudflare"], items: [{ id: "cloudflare", name: "Cloudflare", status: "needs_reauth", reauthAt: null }] }
        : { count: 0, names: [], items: [] },
    refreshPluginAttention: () => Promise.resolve(),
  }));
  // useVoiceMode fetches /api/settings/voice-mode; mock it so the voice status
  // is driven by the test, not a fetch. The default mirrors an idle install.
  vi.doMock("@/hooks/useVoiceMode", () => ({
    useVoiceMode: () => voiceModeMock.value,
  }));
  ({
    Sidebar,
    SIDEBAR_DEFAULT_WIDTH,
    SIDEBAR_RAIL_AT_WIDTH,
    SIDEBAR_RAIL_WIDTH,
  } = await import("@/components/layout/Sidebar"));
  ({ LISTED_NAV_GROUPS, NAV_FOOTER_ITEMS, SETTINGS_HUB_IDS } = await import("@/components/layout/navGroups"));
  ({ HUB_GROUPS } = await import("@/views/settings/hubNav"));
  ({ isSectionId, useEventStore } = await import("@/store/events"));
  ({ useAgentChatStore } = await import("@/store/agentChat"));
  ({ useHomeStore } = await import("@/store/home"));
  ({ useIdeChatStore } = await import("@/store/ideChat"));
  ({ useStatusLightStore } = await import("@/components/layout/statusLightStore"));
  ({ sectionPrefetch } = await import("@/lib/sectionPrefetch"));
  ({ SECTION_PREFETCH_DELAY_MS } = await import("@/hooks/useSectionPrefetch"));
});

afterAll(() => {
  vi.doUnmock("@/components/agentic/LazyIdeProjectTree");
  vi.doUnmock("@/hooks/useOverlayStyle");
  vi.doUnmock("@/hooks/usePluginAttention");
  vi.doUnmock("@/hooks/useVoiceMode");
  vi.resetModules();
});

test.each(["default", "rail"] as const)(
  "sidebar intent warms a destination without navigating (mode=%s)",
  (mode) => {
    const width = mode === "default" ? SIDEBAR_DEFAULT_WIDTH : SIDEBAR_RAIL_WIDTH;
    vi.useFakeTimers();
    const warm = vi.spyOn(sectionPrefetch, "prefetch").mockResolvedValue();
    try {
      useEventStore.setState({ activeSection: "chats" });
      renderSidebar(width);
      expect(warm).not.toHaveBeenCalled();
      fireEvent.focus(screen.getByTestId("sidebar-profile-toggle"));
      act(() => { vi.advanceTimersByTime(SECTION_PREFETCH_DELAY_MS); });
      expect(warm).toHaveBeenCalledExactlyOnceWith("profile");
      expect(useEventStore.getState().activeSection).toBe("chats");
    } finally {
      cleanup();
      warm.mockRestore();
      vi.useRealTimers();
    }
  },
);

// The assistant's row opens its conversation when nothing has; here one is open.
beforeEach(() => {
  useAgentChatStore.setState({ activeSessionId: "lead", opening: false });
  useHomeStore.setState({ agentChatId: null });
});

test("one sidebar on every page: beside the conversation and beside a coding thread it is the same", () => {
  act(() => useEventStore.setState({ activeSection: "chats" }));
  try {
    renderSidebar();
    const aside = screen.getByTestId("sidebar");
    expect(aside.dataset.railed).toBe("false");
    expect(aside.style.width).toBe(`${SIDEBAR_RAIL_WIDTH + SIDEBAR_DEFAULT_WIDTH}px`);
    const parts = ["sidebar-rail", "nav-rail", "sidebar-list", "sidebar-assistant", "ide-thread-tree"];
    for (const id of parts) expect(screen.getByTestId(id), id).toBeTruthy();
    // What the sidebar is made of, part by part, in order.
    const shape = () => [...screen.getByTestId("sidebar").querySelectorAll("[data-testid]")].map((node) => node.getAttribute("data-testid")).join(" ");
    const before = shape();

    act(() => useEventStore.setState({ activeSection: "agentic-ide" }));
    expect(shape()).toBe(before);
    expect(screen.getByTestId("sidebar").style.width).toBe(`${SIDEBAR_RAIL_WIDTH + SIDEBAR_DEFAULT_WIDTH}px`);
    // Only "you are here" moves: the assistant's row is no longer the page on screen.
    expect(screen.getByTestId("sidebar-assistant").getAttribute("aria-current")).toBeNull();
    act(() => useEventStore.setState({ activeSection: "chats" }));
    expect(shape()).toBe(before);
    expect(screen.getByTestId("sidebar-assistant").getAttribute("aria-current")).toBe("page");

    // No switch of any kind: neither the two places nor the coding view's two faces.
    for (const id of ["surface-switch", "ide-layout-switch", "home-surface-switch", "sidebar-mode-switch"]) {
      expect(screen.queryByTestId(id), id).toBeNull();
    }
  } finally {
    // A failure here must not leave the coding section behind for the next test.
    cleanup();
    act(() => useEventStore.setState({ activeSection: "chats" }));
  }
});



function renderSidebar(width?: number) {
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  return render(
    <QueryClientProvider client={client}>
      <Sidebar width={width} />
    </QueryClientProvider>,
  );
}

describe("Sidebar voice header", () => {
  beforeEach(() => {
    useEventStore.setState({
      voiceState: "idle",
      transcription: "",
      transcriptionFinal: true,
      connected: true,
    });
  });

  afterEach(() => {
    cleanup();
  });

  test("does not render the floating mascot bubble while listening", () => {
    // The mascot's listening speech-bubble is anchored to the left of the
    // mascot (right: calc(100% + 10px)). In the sidebar the mascot sits flush
    // against the window edge, so the bubble slides off-screen and only its
    // yellow border + glow bleed back in — the spurious "yellow frame" the
    // user reported. The sidebar must not render that bubble.
    useEventStore.setState({
      voiceState: "listening",
      transcription: "auflegen",
      transcriptionFinal: false,
    });

    const { container } = renderSidebar();

    expect(container.querySelector(".gigi-bubble-listening")).toBeNull();
    expect(container.querySelector(".gigi-bubble")).toBeNull();
  });

  test("no longer shows the live transcription — that lane moved to the voice stage", () => {
    // Since 2026-08-23 the transcript is read on the front page itself
    // (components/home/VoiceStage), where it has the room to be read; the
    // sidebar box would be a second, cramped copy of the same words.
    useEventStore.setState({
      voiceState: "listening",
      transcription: "auflegen",
      transcriptionFinal: false,
    });

    renderSidebar();

    expect(screen.queryByText("auflegen")).toBeNull();
  });

  test("carries no place switch and no duplicate voice controls", () => {
    // There are no two places to pick from: what the main area shows is picked in the list.
    renderSidebar();
    expect(screen.queryByTestId("home-surface-switch")).toBeNull();
    expect(screen.queryByTestId("surface-switch")).toBeNull();
    expect(screen.queryByTestId("sidebar-mode-switch")).toBeNull();
  });
});

describe("Sidebar settings-hub entry", () => {
  beforeEach(() => {
    useEventStore.setState({
      voiceState: "idle",
      transcription: "",
      transcriptionFinal: true,
      connected: true,
      voiceReady: true,
      activeSection: "chats",
    });
  });

  afterEach(() => {
    cleanup();
  });

  test("the profile button opens the hub on the Profile tab", () => {
    // The popup is gone: one click lands in the Settings hub, on Profile.
    renderSidebar();

    fireEvent.click(screen.getByTestId("sidebar-profile-toggle"));

    expect(useEventStore.getState().activeSection).toBe("profile");
  });

  test("the profile button stays lit while any hub section is on screen", () => {
    // It IS the hub's entry point, so it carries "you are here" for all of
    // the hub's sections — including ones only reachable from inside the hub.
    useEventStore.setState({ activeSection: "appshots" });
    renderSidebar();

    expect(screen.getByTestId("sidebar-profile-toggle").className).toMatch(
      /(^| )bg-secondary( |$)/,
    );
  });

  test("the profile button is calm on non-hub sections", () => {
    useEventStore.setState({ activeSection: "board" });
    renderSidebar();

    expect(screen.getByTestId("sidebar-profile-toggle").className).not.toMatch(
      /(^| )bg-secondary( |$)/,
    );
  });

  test("opens no popup — the hub is the only destination", () => {
    renderSidebar();
    fireEvent.click(screen.getByTestId("sidebar-profile-toggle"));

    expect(screen.queryByTestId("sidebar-profile-panel")).toBeNull();
    expect(screen.queryByTestId("sidebar-brain-card")).toBeNull();
  });
});

describe("Sidebar assistant row", () => {
  beforeEach(() => {
    useEventStore.setState({
      voiceState: "idle",
      transcription: "",
      transcriptionFinal: true,
      connected: true,
      voiceReady: true,
      activeSection: "chats",
    });
  });

  afterEach(() => {
    cleanup();
    act(() => useEventStore.setState({ activeSection: "chats" }));
  });

  test("renders the name the person gave the assistant (never a fixed one)", () => {
    // A user who renames the assistant (e.g. to "Ruben") never sees a stale name.
    useEventStore.setState({ assistantName: "Ruben" });

    renderSidebar();

    const name = screen.getByTestId("sidebar-assistant-name").textContent ?? "";
    expect(name).toBe("Ruben");
    expect(screen.getByTestId("sidebar").textContent).not.toContain("Jarvis");
    expect(screen.getByTestId("sidebar").textContent).not.toContain("Alfred");
  });

  test("follows a live assistant-name change", () => {
    useEventStore.setState({ assistantName: "Nova" });
    renderSidebar();
    const name = () => screen.getByTestId("sidebar-assistant-name").textContent ?? "";
    expect(name()).toBe("Nova");

    act(() => {
      useEventStore.setState({ assistantName: "Athena" });
    });

    expect(name()).toBe("Athena");
  });

  test("says the product's word until a name is known", () => {
    useEventStore.setState({ assistantName: "Assistant" });
    renderSidebar();
    expect(screen.getByTestId("sidebar-assistant-name").textContent).toBe("Dodaios");
  });

  test("stands under New chat, above the list, and is the page on screen beside the conversation", () => {
    renderSidebar();
    const row = screen.getByTestId("sidebar-assistant");
    expect(row.getAttribute("aria-current")).toBe("page");
    const list = screen.getByTestId("ide-thread-tree");
    expect(row.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByTestId("sidebar-new-chat").compareDocumentPosition(row) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // Set apart from the chats under it: it does not scroll away with them.
    expect(list.parentElement?.contains(row)).toBe(false);
  });

  test("a click opens the conversation from another page, and nothing else changes", () => {
    act(() => useEventStore.setState({ activeSection: "agentic-ide" }));
    renderSidebar();
    const width = screen.getByTestId("sidebar").style.width;
    fireEvent.click(screen.getByTestId("sidebar-assistant"));
    expect(useEventStore.getState().activeSection).toBe("chats");
    expect(screen.getByTestId("sidebar").style.width).toBe(width);
    expect(screen.getByTestId("sidebar-assistant").getAttribute("aria-current")).toBe("page");
  });

  test("the voice path's dot stays on the assistant's face", () => {
    renderSidebar();
    const dot = screen.getByTestId("assistant-voice-dot");
    expect(dot.className).toContain("bg-success");
    expect(dot.getAttribute("aria-label")).toBe("Ready");
    act(() => useEventStore.setState({ voiceState: "error" }));
    expect(screen.getByTestId("assistant-voice-dot").className).toContain("bg-destructive");
  });

  test("search stands in the list's head, not on the rail", () => {
    renderSidebar();
    const search = screen.getByTestId("sidebar-search");
    expect(screen.getByTestId("sidebar-list").contains(search)).toBe(true);
    expect(screen.getByTestId("sidebar-rail").contains(search)).toBe(false);
    expect(screen.queryByTestId("sidebar-search-row")).toBeNull();
  });
});

describe("Sidebar plugin reconnect indicator", () => {
  beforeEach(() => {
    useEventStore.setState({ connected: true, voiceReady: true });
  });

  afterEach(() => {
    cleanup();
    pluginAttentionMock.needsReconnect = false;
  });

  test("marks the profile button when a plugin needs reconnect", () => {
    // A revoked / expired plugin must be visible app-wide, not only on the
    // Plugins page. Plugins are reached through Settings, so the button that
    // leads there carries the amber dot and names the plugin.
    pluginAttentionMock.needsReconnect = true;

    renderSidebar();

    const dot = screen.getByTestId("sidebar-profile-attention");
    expect(dot.getAttribute("aria-label")).toContain("Cloudflare");
    expect(dot.className).toContain("bg-warning");
  });

  test("no dot when every plugin is healthy", () => {
    pluginAttentionMock.needsReconnect = false;

    renderSidebar();

    expect(screen.queryByTestId("sidebar-profile-attention")).toBeNull();
  });
});

describe("Sidebar voice-boot indicator", () => {
  beforeEach(() => {
    useEventStore.setState({
      voiceState: "idle",
      transcription: "",
      transcriptionFinal: true,
      connected: true,
      voiceReady: false,
    });
  });

  afterEach(() => {
    cleanup();
  });

  test("shows a 'Voice starting…' spinner while connected but voice not ready", () => {
    // The window connects in ~1s but the voice feature warms up ~20s in the
    // background. During that gap the header must signal "starting", not the
    // normal idle "Ready" state (which would imply the mic already works).
    useEventStore.setState({ connected: true, voiceReady: false });

    renderSidebar();

    // Spelled out under the name, with a spinner on the assistant's face in place of the dot.
    expect(screen.getByText("Voice starting…")).toBeTruthy();
    expect(screen.getByTestId("voice-starting-spinner")).toBeTruthy();
    expect(screen.queryByTestId("assistant-voice-dot")).toBeNull();
    // The normal idle voice label must NOT be shown during warmup.
    expect(screen.queryByText("Ready")).toBeNull();
  });

  test("reverts to the normal voice state once voice is ready", () => {
    useEventStore.setState({ connected: true, voiceReady: true, voiceState: "idle" });

    renderSidebar();

    // At rest the dot on the assistant's face alone says "fine"; no line of text here.
    expect(screen.queryByText("Ready")).toBeNull();
    expect(screen.queryByText("Voice starting…")).toBeNull();
    expect(screen.queryByTestId("sidebar-voice-label")).toBeNull();
  });

  test("shows 'Offline' (not the spinner) when disconnected and NOT warming", () => {
    // Truly offline: no live socket AND the WS is not in the fast-boot warming
    // loop (no 1013) — the honest state is Offline.
    useEventStore.setState({ connected: false, voiceReady: false, wsWarming: false });

    renderSidebar();

    expect(screen.getByText("Offline")).toBeTruthy();
    expect(screen.queryByText("Voice starting…")).toBeNull();
  });

  test("shows the booting label + spinner (not Offline) while warming", () => {
    // Disconnected but the fast-boot bootstrap keeps closing the WS with 1013:
    // the backend is still starting, so the honest state is "Starting…", not
    // the alarming "Offline".
    useEventStore.setState({ connected: false, voiceReady: false, wsWarming: true });

    renderSidebar();

    expect(screen.getByText("Starting…")).toBeTruthy();
    expect(screen.queryByText("Offline")).toBeNull();
  });
});

/*
 * The rail alone — what is left of the sidebar when its list is dragged shut.
 *
 * The seam used to stop at 200 px, which is still wide enough to read every
 * label; over a workspace of a dozen terminals that meant a fifth of the window
 * stayed spent on a list nobody was reading. Two things have to hold for the
 * rail to be a sidebar rather than a broken one: every destination is still
 * REACHABLE, and every icon still SAYS what it is.
 *
 * Anchored on test ids rather than text: labels are translated, so asserting
 * on them would make these pass or fail with the active locale.
 */
describe("Sidebar icon rail", () => {
  beforeEach(() => {
    useEventStore.setState({
      voiceState: "idle",
      transcription: "",
      transcriptionFinal: true,
      connected: true,
      voiceReady: true,
      assistantName: "George",
      activeSection: "agentic-ide",
    });
  });

  afterEach(() => {
    cleanup();
    act(() => useEventStore.setState({ activeSection: "chats" }));
  });

  test("shows its list at the designed width", () => {
    renderSidebar(SIDEBAR_DEFAULT_WIDTH);

    expect(screen.getByTestId("sidebar").dataset.railed).toBe("false");
    expect(screen.getByTestId("sidebar-list")).toBeTruthy();
    expect(screen.getByTestId("sidebar-assistant-name").textContent).toBe("George");
  });

  test("folds the list away once dragged past the snap point", () => {
    renderSidebar(SIDEBAR_RAIL_AT_WIDTH - 1);

    const aside = screen.getByTestId("sidebar");
    expect(aside.dataset.railed).toBe("true");
    // Snapped, not clipped: the band between the rail and a readable list
    // shows half a word per row and reads as a rendering fault, so it is
    // skipped rather than rendered at the dragged width.
    expect(aside.style.width).toBe(`${SIDEBAR_RAIL_WIDTH}px`);
    expect(screen.queryByTestId("sidebar-list")).toBeNull();
    expect(screen.queryByTestId("ide-thread-tree")).toBeNull();
  });

  test("keeps the assistant on the rail, under the house, named, and only one tile lit", () => {
    renderSidebar(SIDEBAR_RAIL_WIDTH);
    expect(screen.getByTestId("sidebar-home").compareDocumentPosition(screen.getByTestId("sidebar-assistant")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByTestId("sidebar-home").getAttribute("aria-current")).toBe("true");
    act(() => useEventStore.setState({ activeSection: "chats" }));
    expect(screen.getByTestId("sidebar-home").getAttribute("aria-current")).toBeNull();
    expect(screen.getByTestId("sidebar-assistant").getAttribute("aria-current")).toBe("page");
    act(() => useEventStore.setState({ activeSection: "agentic-ide" }));

    const assistant = screen.getByTestId("sidebar-assistant");
    expect(assistant.getAttribute("aria-label")).toBe("George");
    // An icon only: it says its name to a screen reader and on hover, and prints none.
    expect(assistant.textContent).toBe("");
    expect(screen.getByTestId("assistant-voice-dot")).toBeTruthy();
    fireEvent.click(assistant);
    expect(useEventStore.getState().activeSection).toBe("chats");
  });

  test("keeps the rail canvas transparent and every page icon on it", () => {
    renderSidebar(SIDEBAR_RAIL_WIDTH);

    const sidebar = screen.getByTestId("sidebar");
    expect(sidebar.querySelector(".jarvis-shell-surface")).toBeNull();
    for (const id of ["sidebar-home", "sidebar-shortcut-plugins", "sidebar-profile-toggle", "nav-row-marketplace"]) {
      expect(screen.getByTestId(id), id).toBeTruthy();
    }
    expect(screen.queryByTestId("earlier-chats")).toBeNull();
  });

  test("keeps the spoken words and the voice label off the rail", () => {
    // Both are label-shaped and cannot say anything useful in 64 px.
    // They step aside rather than being clipped into unreadable stubs.
    useEventStore.setState({
      voiceState: "listening",
      transcription: "auflegen",
      transcriptionFinal: false,
    });

    renderSidebar(SIDEBAR_RAIL_WIDTH);

    expect(screen.queryByText("auflegen")).toBeNull();
    expect(screen.queryByTestId("sidebar-voice-label")).toBeNull();
    // …and the state itself is still on the assistant's face.
    expect(screen.getByTestId("assistant-voice-dot").getAttribute("aria-label")).toBe("Listening");
  });
});

/**
 * The collapse state (the toggle itself moved to the window caption).
 *
 * The sidebar header no longer carries its own button — it lives in the
 * caption's leading navigation (SectionNavButtons, owned by TopBar), beside
 * back/forward, so the controls sit in the empty caption corner on every
 * section. The collapsed STATE still belongs to the sidebar: the rail wins
 * while it holds, and the drag stays as the finer way in.
 */
describe("Sidebar collapse state", () => {
  beforeEach(() => {
    useEventStore.setState({ activeSection: "agentic-ide", connected: true });
  });

  afterEach(() => {
    cleanup();
    act(() => useEventStore.setState({ activeSection: "chats" }));
  });

  function renderCollapsed(collapsed: boolean) {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
      <QueryClientProvider client={client}>
        <Sidebar
          width={SIDEBAR_DEFAULT_WIDTH}
          collapsed={collapsed}
        />
      </QueryClientProvider>,
    );
  }

  test("collapses to the rail even at a wide dragged width", () => {
    renderCollapsed(true);

    const aside = screen.getByTestId("sidebar");
    // The collapse is a STATE, not a width: the dragged 280 px is remembered
    // for the expand, and the rail wins while collapsed.
    expect(aside.dataset.railed).toBe("true");
    expect(aside.style.width).toBe(`${SIDEBAR_RAIL_WIDTH}px`);
  });

  test("expands to the dragged width once the state lifts", () => {
    const { rerender } = renderCollapsed(true);
    expect(screen.getByTestId("sidebar").dataset.railed).toBe("true");

    const client = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    rerender(
      <QueryClientProvider client={client}>
        <Sidebar
          width={SIDEBAR_DEFAULT_WIDTH}
          collapsed={false}
        />
      </QueryClientProvider>,
    );

    expect(screen.getByTestId("sidebar").dataset.railed).toBe("false");
  });

  test("beside the conversation the list shows as it does on every page", () => {
    // Until 2026-12-01 the column was the rail alone here, at any width.
    act(() => useEventStore.setState({ activeSection: "chats" }));
    renderCollapsed(false);

    const aside = screen.getByTestId("sidebar");
    expect(aside.dataset.railed).toBe("false");
    expect(aside.style.width).toBe(`${SIDEBAR_RAIL_WIDTH + SIDEBAR_DEFAULT_WIDTH}px`);
    expect(screen.getByTestId("nav-rail")).toBeTruthy();
    expect(screen.getByTestId("sidebar-list")).toBeTruthy();
    // No line of text at the foot: the person's name is the button's hover bubble.
    expect(screen.queryByTestId("sidebar-profile-name")).toBeNull();
  });

  test("carries no toggle of its own — the caption owns it", () => {
    // The header button moved to the caption's leading navigation
    // (SectionNavButtons): a sidebar that flipped its own state would drift
    // from the shell that owns the width beside it.
    renderCollapsed(false);

    expect(screen.queryByTestId("sidebar-collapse-toggle")).toBeNull();
    expect(screen.getByTestId("sidebar")).toBeTruthy();
  });
});

describe("the sidebar's rail holds the pages reached most and what needs the person", () => {
  // The rail's tiles are a lazy chunk; fetching it once here keeps its first load out of a test's own time limit.
  beforeAll(async () => { await import("@/components/layout/RailNoticeTiles"); });
  beforeEach(() => {
    useEventStore.setState({ activeSection: "chats", connected: true });
    useIdeChatStore.setState({ workspaces: [], view: "chat" });
  });
  afterEach(() => cleanup());

  test("lists no sections of its own", () => {
    renderSidebar();
    for (const id of ["agents", "dictation", "visualization", "agentic-ide", "plugins", "memory", "self-build", "verse"]) {
      expect(screen.queryByTestId(`nav-row-${id}`)).toBeNull();
    }
    expect(screen.queryByTestId("sidebar-more-toggle")).toBeNull();
    expect(screen.queryByTestId("sidebar-due")).toBeNull();
    expect(screen.queryByTestId("earlier-chats")).toBeNull();
  });

  test("offers the house and the pages reached most, in the maintainer's order", () => {
    renderSidebar();
    // The conversation is not one of them: the assistant leads the list beside the rail.
    expect(screen.queryByTestId("sidebar-shortcut-chats")).toBeNull();
    const rows = ["sidebar-home", "sidebar-shortcut-plugins", "sidebar-shortcut-dictation", "sidebar-shortcut-visualization", "sidebar-shortcut-appshots"]
      .map((id) => screen.getByTestId(id));
    for (let i = 1; i < rows.length; i++) {
      expect(rows[i - 1].compareDocumentPosition(rows[i]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
    // Icons only: each says its name to a screen reader, none prints it.
    for (const row of rows) {
      expect(row.getAttribute("aria-label")).toBeTruthy();
      expect(row.textContent).toBe("");
    }
    fireEvent.click(screen.getByTestId("sidebar-shortcut-appshots"));
    expect(useEventStore.getState().activeSection).toBe("appshots");
    expect(screen.getByTestId("sidebar-shortcut-appshots").getAttribute("aria-current")).toBe("page");
    fireEvent.click(screen.getByTestId("sidebar-assistant"));
    expect(useEventStore.getState().activeSection).toBe("chats");
  });

  test("shows what waits on the person as a tile, with no list and no heading", async () => {
    renderSidebar();
    expect(screen.queryByTestId("rail-notices")).toBeNull();
    act(() => useStatusLightStore.setState({ light: {
      counts: { running: 0, needs_you: 1 }, running: [], trouble: [], findings: [], tone: "calm",
      needs_you: [{ kind: "approval", id: "a1", title: "Write the July manifest", state: "waiting", link: { section: "board" } }],
    } }));
    const tile = await screen.findByTestId("rail-notice");
    expect(tile.dataset.tone).toBe("needs");
    expect(tile.dataset.ask).toBe("approval");
    expect(tile.getAttribute("aria-label")).toContain("Write the July manifest");
    // The old list and its "Needs you" heading are gone from the column.
    expect(screen.queryByTestId("sidebar-status")).toBeNull();
    expect(screen.getByTestId("sidebar").textContent).not.toContain("Needs you");
    fireEvent.click(tile);
    expect(useEventStore.getState().activeSection).toBe("board");
    act(() => useStatusLightStore.setState({ light: null }));
  });

  test("a failing provider reads as its name and what is wrong, and opens the API keys", async () => {
    renderSidebar();
    act(() => useStatusLightStore.setState({ light: {
      counts: { running: 0, needs_you: 0 }, running: [], needs_you: [], trouble: [], tone: "warn",
      findings: [{
        id: "seat_failure:openai-live-subscription:realtime:model_unavailable", kind: "seat_failure",
        title: "openai-live-subscription (realtime) is failing: model_unavailable",
        provider: "OpenAI GPT-Live (ChatGPT subscription)", provider_id: "openai-live-subscription",
        modality: "realtime", status: "model_unavailable",
      }],
    } }));
    const row = await screen.findByTestId("rail-notice");
    expect(row.dataset.tone).toBe("trouble");
    const name = row.getAttribute("aria-label") ?? "";
    expect(name).toContain("OpenAI GPT-Live: model not available");
    expect(name).toContain("ChatGPT subscription");
    expect(name).not.toContain("model_unavailable");
    fireEvent.click(row);
    expect(useEventStore.getState().activeSection).toBe("apikeys");
    act(() => useStatusLightStore.setState({ light: null }));
  });

  test("keeps the marketplace beside the profile button", () => {
    renderSidebar();
    fireEvent.click(screen.getByTestId("nav-row-marketplace"));
    expect(useEventStore.getState().activeSection).toBe("marketplace");
  });

  test("the profile button opens the hub — hub tabs are the hub's own tests", () => {
    // No popup anymore: entries like Spend live in the hub's left nav
    // (see SettingsHubView.test), so one click on the profile button is the
    // whole interaction and it lands on the Profile tab.
    renderSidebar();
    fireEvent.click(screen.getByTestId("sidebar-profile-toggle"));
    expect(useEventStore.getState().activeSection).toBe("profile");
    expect(screen.queryByTestId("sidebar-profile-panel")).toBeNull();
  });

  test("every listed destination remains reachable", () => {
    renderSidebar();
    // Every hub id is still a valid section id — an id the hub lists
    // that stops resolving strands deep links, the deck and voice commands.
    for (const item of [...LISTED_NAV_GROUPS.flat(), ...NAV_FOOTER_ITEMS]) {
      expect(isSectionId(item.id), item.id).toBe(true);
    }
    for (const id of SETTINGS_HUB_IDS) {
      expect(isSectionId(id)).toBe(true);
    }
    // Settings stays focused on settings, keeping only Memory under Assistant.
    const hubLinks = HUB_GROUPS.flatMap((group) => group.entries).flatMap((entry) => (entry.kind === "link" ? [entry.id] : []));
    expect(hubLinks).toEqual(["memory"]);
  });
});
