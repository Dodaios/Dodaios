import { act, cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterAll, afterEach, beforeAll, expect, test, vi } from "vitest";

const loads: string[] = [];

let MainView: typeof import("./MainView").MainView;
let useEventStore: typeof import("@/store/events").useEventStore;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/views/ChatsSurface", () => ({ ChatsSurface: () => <div>home</div> }));
  vi.doMock("@/views/SettingsHubView", () => {
    loads.push("settings");
    return { SettingsHubDialog: () => null };
  });
  vi.doMock("@/views/society/SocietyView", () => {
    loads.push("agents");
    return { SocietyView: () => <div>agents ready</div> };
  });
  vi.doMock("@/views/MemoryView", () => {
    loads.push("memory");
    return { MemoryView: () => <div>memory ready</div> };
  });
  vi.doMock("@/views/PluginsDialog", () => {
    loads.push("plugins");
    return { PluginsDialog: () => null };
  });
  vi.doMock("@/views/AgenticIdeView", () => {
    loads.push("ide");
    return { AgenticIdeView: () => null };
  });
  vi.doMock("@/views/SessionsView", () => {
    loads.push("sessions");
    return { SessionsView: () => null };
  });
  vi.doMock("@/views/ClisHubView", () => {
    loads.push("clis");
    return { ClisHubView: () => null };
  });
  vi.doMock("@/views/DocsView", () => {
    loads.push("docs");
    return { DocsView: () => null };
  });
  vi.doMock("@/views/BoardView", () => {
    loads.push("board");
    return { BoardView: () => null };
  });
  vi.doMock("@/views/VoiceHubView", () => {
    loads.push("voice");
    return { VoiceHubView: () => null };
  });
  vi.doMock("@/views/VisualizationView", () => {
    loads.push("artifacts");
    return { VisualizationView: () => null };
  });
  vi.doMock("@/views/MarketplaceView", () => {
    loads.push("marketplace");
    return { MarketplaceView: () => null };
  });
  ({ MainView } = await import("./MainView"));
  ({ useEventStore } = await import("@/store/events"));
});

afterAll(() => {
  vi.doUnmock("@/views/ChatsSurface");
  vi.doUnmock("@/views/SettingsHubView");
  vi.doUnmock("@/views/society/SocietyView");
  vi.doUnmock("@/views/MemoryView");
  vi.doUnmock("@/views/PluginsDialog");
  vi.doUnmock("@/views/AgenticIdeView");
  vi.doUnmock("@/views/SessionsView");
  vi.doUnmock("@/views/ClisHubView");
  vi.doUnmock("@/views/DocsView");
  vi.doUnmock("@/views/BoardView");
  vi.doUnmock("@/views/VoiceHubView");
  vi.doUnmock("@/views/VisualizationView");
  vi.doUnmock("@/views/MarketplaceView");
  vi.resetModules();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

test("an idle home window loads no unused sections or speculative data; navigation still loads its view", async () => {
  vi.useFakeTimers();
  useEventStore.setState({ activeSection: "chats", solo: false });
  const client = new QueryClient();
  const prefetch = vi.spyOn(client, "prefetchQuery").mockResolvedValue(undefined);
  render(<QueryClientProvider client={client}><MainView /></QueryClientProvider>);

  // Give both idle-callback and timer implementations enough slots to drain
  // the old blanket warm-up, without measuring wall time on a busy host.
  for (let i = 0; i < 15; i += 1) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4_000);
      await vi.dynamicImportSettled();
    });
  }
  expect(loads).toEqual([]);
  expect(prefetch).not.toHaveBeenCalled();
  expect(screen.getByText("home")).toBeDefined();

  await act(async () => {
    useEventStore.getState().setActiveSection("memory");
    await vi.dynamicImportSettled();
  });
  expect(loads).toEqual(["memory"]);
  expect(screen.getByText("memory ready")).toBeDefined();
  client.clear();
}, 30_000);
