import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import {
  Sidebar,
  SIDEBAR_DEFAULT_WIDTH,
  SIDEBAR_RAIL_AT_WIDTH,
} from "@/components/layout/Sidebar";
import { SETTINGS_HUB_IDS } from "@/components/layout/navGroups";
import { useEventStore } from "@/store/events";
import { useAgentChatStore } from "@/store/agentChat";
import { useHomeStore } from "@/store/home";
import { sectionPrefetch } from "@/lib/sectionPrefetch";
import { SECTION_PREFETCH_DELAY_MS } from "@/hooks/useSectionPrefetch";

vi.mock("@/components/agentic/LazyIdeProjectTree", () => ({
  LazyIdeProjectTree: () => <div data-testid="ide-thread-tree" />,
}));

const pluginAttentionMock = vi.hoisted(() => ({ needsReconnect: false }));
vi.mock("@/hooks/usePluginAttention", () => ({
  usePluginAttention: () =>
    pluginAttentionMock.needsReconnect
      ? { count: 1, names: ["Cloudflare"], items: [{ id: "cloudflare", name: "Cloudflare", status: "needs_reauth", reauthAt: null }] }
      : { count: 0, names: [], items: [] },
  refreshPluginAttention: () => Promise.resolve(),
}));

const voiceModeMock = vi.hoisted(() => ({
  value: {
    activeProvider: null as string | null,
    activeProviderLabel: null as string | null,
    activeModel: null as string | null,
    sessionActive: false,
    activeSessionProvider: "",
    activeSessionModel: "",
  },
}));
vi.mock("@/hooks/useVoiceMode", () => ({
  useVoiceMode: () => voiceModeMock.value,
}));

function renderSidebar(width = SIDEBAR_DEFAULT_WIDTH, collapsed = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <Sidebar width={width} collapsed={collapsed} />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  pluginAttentionMock.needsReconnect = false;
  useEventStore.setState({
    activeSection: "chats",
    assistantName: "Dodaios",
    connected: true,
    wsWarming: false,
    voiceReady: true,
    voiceState: "idle",
  });
  useAgentChatStore.setState({ activeSessionId: "lead", opening: false });
  useHomeStore.setState({ agentChatId: null });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("Unified single-column Sidebar", () => {
  test("renders the unified sidebar with streamlined navigation, thread tree, and profile footer", () => {
    renderSidebar();
    const aside = screen.getByTestId("sidebar");
    expect(aside.style.width).toBe(`${SIDEBAR_DEFAULT_WIDTH}px`);

    for (const id of [
      "sidebar-list",
      "sidebar-head",
      "sidebar-new-chat",
      "sidebar-search",
      "sidebar-shortcut-dictation",
      "sidebar-shortcut-visualization",
      "sidebar-shortcut-plugins",
      "sidebar-assistant",
      "ide-thread-tree",
      "sidebar-profile-toggle",
    ]) {
      expect(screen.getByTestId(id), id).toBeTruthy();
    }

    // No separate 52px icon rail anymore.
    expect(screen.queryByTestId("sidebar-rail")).toBeNull();
    expect(screen.queryByTestId("nav-rail")).toBeNull();
  });

  test("stays identical across chats and coding threads, updating only the active highlight", () => {
    act(() => useEventStore.setState({ activeSection: "chats" }));
    renderSidebar();
    expect(screen.getByTestId("sidebar-assistant").getAttribute("aria-current")).toBe("page");

    act(() => useEventStore.setState({ activeSection: "agentic-ide" }));
    expect(screen.getByTestId("sidebar-assistant").getAttribute("aria-current")).toBeNull();
    expect(screen.getByTestId("sidebar").style.width).toBe(`${SIDEBAR_DEFAULT_WIDTH}px`);
  });

  test("folds away cleanly when collapsed or dragged narrower than snap width", () => {
    const { rerender } = renderSidebar(SIDEBAR_DEFAULT_WIDTH, true);
    expect(screen.queryByTestId("sidebar")).toBeNull();

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    rerender(
      <QueryClientProvider client={client}>
        <Sidebar width={SIDEBAR_RAIL_AT_WIDTH - 1} collapsed={false} />
      </QueryClientProvider>,
    );
    expect(screen.queryByTestId("sidebar")).toBeNull();
  });

  test("warms profile destination on focus without navigating", () => {
    vi.useFakeTimers();
    const warm = vi.spyOn(sectionPrefetch, "prefetch").mockResolvedValue();
    try {
      renderSidebar();
      fireEvent.focus(screen.getByTestId("sidebar-profile-toggle"));
      act(() => {
        vi.advanceTimersByTime(SECTION_PREFETCH_DELAY_MS);
      });
      expect(warm).toHaveBeenCalledExactlyOnceWith("profile");
      expect(useEventStore.getState().activeSection).toBe("chats");
    } finally {
      vi.useRealTimers();
    }
  });

  test("profile button opens the settings hub and stays lit across hub sections", () => {
    renderSidebar();
    fireEvent.click(screen.getByTestId("sidebar-profile-toggle"));
    expect(useEventStore.getState().activeSection).toBe("profile");

    for (const id of SETTINGS_HUB_IDS) {
      act(() => useEventStore.setState({ activeSection: id }));
      expect(screen.getByTestId("sidebar-profile-toggle").className).toContain("bg-secondary");
    }
  });

  test("shows attention dot on profile button when a plugin needs reconnect", () => {
    pluginAttentionMock.needsReconnect = true;
    renderSidebar();
    expect(screen.getByTestId("sidebar-profile-attention")).toBeTruthy();
  });

  test("omits attention dot when all plugins are healthy", () => {
    pluginAttentionMock.needsReconnect = false;
    renderSidebar();
    expect(screen.queryByTestId("sidebar-profile-attention")).toBeNull();
  });
});
