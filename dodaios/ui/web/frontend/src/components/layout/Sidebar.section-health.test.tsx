/**
 * Sidebar API-Keys alert dot.
 *
 * The API-Keys tab dots already say "this section is broken" once you are on the
 * page. The sidebar drills that one level up: a red dot on the "API Keys" nav row
 * makes a set-up-but-failing provider visible from anywhere in the app. Only a
 * hard "error" lights it — the amber "needs_setup" state stays off the bar so a
 * fresh install isn't permanently flagged.
 */
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render as rtlRender, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import type { SectionHealth } from "@/hooks/useProviders";

let mockHealth: Record<string, SectionHealth> = {};

let Sidebar: typeof import("@/components/layout/Sidebar").Sidebar;
let useEventStore: typeof import("@/store/events").useEventStore;
let useAgentChatStore: typeof import("@/store/agentChat").useAgentChatStore;
let resetAppInstanceCache: typeof import("@/hooks/useAppInstance").resetAppInstanceCache;

beforeAll(async () => {
  vi.resetModules();
  // Prevent lazy child chunks (TopBar, ThreadTree) and background boot polls from
  // loading or firing timers asynchronously after the test environment tears down.
  vi.doMock("@/components/agentic/LazyIdeProjectTree", () => ({
    LazyIdeProjectTree: () => <div data-testid="ide-thread-tree" />,
  }));
  vi.doMock("@/components/layout/TopBar", () => ({
    UpdateButton: () => null,
  }));
  vi.doMock("@/lib/bootStagger", () => ({
    bootSettled: () => Promise.resolve(),
  }));
  vi.doMock("@/hooks/usePluginAttention", () => ({
    usePluginAttention: () => ({ count: 0, names: [], items: [] }),
    refreshPluginAttention: () => Promise.resolve(),
  }));
  vi.doMock("@/hooks/useOverlayStyle", () => ({
    useOverlayStyle: () => ({
      config: { style: "jarvis_bar", options: ["jarvis_bar", "voice_orb", "none"] },
      loading: false,
      error: null,
      refetch: () => {},
      saveStyle: () => {},
    }),
  }));
  vi.doMock("@/hooks/useVoiceReadiness", () => ({
    useVoiceReadiness: () => ({
      connected: true,
      voiceWarming: false,
      bootWarming: false,
      warming: false,
    }),
  }));
  vi.doMock("@/hooks/useVoiceMode", () => ({
    useVoiceMode: () => ({
      realtimeAvailable: false,
      isLoading: false,
    }),
  }));
  vi.doMock("@/hooks/useProviders", async () => {
    const actual = await vi.importActual<typeof import("@/hooks/useProviders")>("@/hooks/useProviders");
    return {
      ...actual,
      useSectionHealth: () => ({ health: mockHealth, reload: vi.fn() }),
    };
  });
  ({ Sidebar } = await import("@/components/layout/Sidebar"));
  ({ useEventStore } = await import("@/store/events"));
  ({ useAgentChatStore } = await import("@/store/agentChat"));
  ({ resetAppInstanceCache } = await import("@/hooks/useAppInstance"));
});

afterAll(async () => {
  await new Promise((resolve) => setTimeout(resolve, 0));
  vi.doUnmock("@/components/agentic/LazyIdeProjectTree");
  vi.doUnmock("@/components/layout/TopBar");
  vi.doUnmock("@/lib/bootStagger");
  vi.doUnmock("@/hooks/usePluginAttention");
  vi.doUnmock("@/hooks/useOverlayStyle");
  vi.doUnmock("@/hooks/useVoiceReadiness");
  vi.doUnmock("@/hooks/useVoiceMode");
  vi.doUnmock("@/hooks/useProviders");
  vi.resetModules();
});

const clients: QueryClient[] = [];

// The sidebar carries the recent-runs block (a query) since 2026-08-23, so it
// mounts under a query client like the app does.
function render(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  clients.push(client);
  return rtlRender(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

beforeEach(() => {
  mockHealth = {};
  resetAppInstanceCache();
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => ({ ok: false, status: 404, json: async () => ({}) }) as Response),
  );
  useEventStore.setState({ activeSection: "chats" });
  useAgentChatStore.setState({ activeSessionId: "lead", opening: false });
});

afterEach(async () => {
  for (const client of clients) {
    await client.cancelQueries();
  }
  cleanup();
  for (const client of clients) {
    client.clear();
  }
  clients.length = 0;
  await act(async () => {
    await Promise.resolve();
  });
  await new Promise((resolve) => setTimeout(resolve, 0));
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe("Sidebar — API-Keys alert dot", () => {
  it("shows a red attention dot on the profile button when a section reports error", () => {
    mockHealth = {
      realtime: { status: "error", reason: "no_credits", detail: "OpenAI GPT-Live: out of credit", subject_id: "openai-live" },
      subagents: { status: "ok", reason: "ok", detail: "", subject_id: null },
    };
    render(<Sidebar />);
    // The profile button IS the Settings hub's entry point now, so its dot is
    // the app-wide signal; the per-row dot lives on the hub's own nav (see
    // SettingsHubView.test).
    const dot = screen.getByTestId("sidebar-profile-attention");
    expect(dot).toBeTruthy();
    expect(dot.className).toMatch(/bg-destructive/);
  });

  it("ignores a failing section the API Keys page does not show", () => {
    mockHealth = {
      brain: { status: "error", reason: "rate_limited", detail: "OpenRouter: rate limited", subject_id: "openrouter" },
      stt: { status: "error", reason: "bad_key", detail: "Groq STT: key invalid", subject_id: "groq-api" },
    };
    render(<Sidebar />);
    expect(screen.queryByTestId("sidebar-profile-attention")).toBeNull();
  });

  it("stays calm (no dot) when nothing is broken", () => {
    mockHealth = {
      brain: { status: "needs_setup", reason: "not_configured", detail: "", subject_id: "openrouter" },
      tts: { status: "ok", reason: "ok", detail: "", subject_id: "gemini-flash-tts" },
      stt: { status: "unknown", reason: "unknown", detail: "", subject_id: "groq-api" },
    };
    render(<Sidebar />);
    expect(screen.queryByTestId("nav-alert-apikeys")).toBeNull();
  });

  it("stays calm when health hasn't loaded yet (empty map)", () => {
    mockHealth = {};
    render(<Sidebar />);
    expect(screen.queryByTestId("nav-alert-apikeys")).toBeNull();
  });
});
