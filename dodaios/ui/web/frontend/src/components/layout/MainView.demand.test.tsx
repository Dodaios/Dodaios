import { act, cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterAll, afterEach, beforeAll, expect, it, vi } from "vitest";

const loads = { memory: 0, settings: 0 };

let MainView: typeof import("./MainView").MainView;
let useEventStore: typeof import("@/store/events").useEventStore;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/views/ChatsSurface", () => ({ ChatsSurface: () => <div>Current chat</div> }));
  vi.doMock("@/views/MemoryView", () => {
    loads.memory += 1;
    return { MemoryView: () => <div>Requested memory</div> };
  });
  vi.doMock("@/views/SettingsHubView", () => {
    loads.settings += 1;
    return { SettingsHubDialog: () => <div>Settings</div> };
  });
  ({ MainView } = await import("./MainView"));
  ({ useEventStore } = await import("@/store/events"));
});

afterAll(() => {
  vi.doUnmock("@/views/ChatsSurface");
  vi.doUnmock("@/views/MemoryView");
  vi.doUnmock("@/views/SettingsHubView");
  vi.resetModules();
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

it("does not execute unused sections or warm API queries while idle, then loads the requested section", async () => {
  vi.useFakeTimers();
  const idle = vi.fn((callback: () => void) => window.setTimeout(callback, 1));
  vi.stubGlobal("requestIdleCallback", idle);
  vi.stubGlobal("cancelIdleCallback", window.clearTimeout);
  const client = new QueryClient();
  const prefetch = vi.spyOn(client, "prefetchQuery");
  useEventStore.setState({ activeSection: "chats", solo: false });
  render(<QueryClientProvider client={client}><MainView /></QueryClientProvider>);
  expect(screen.getByText("Current chat")).toBeTruthy();
  await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
  expect(loads).toEqual({ memory: 0, settings: 0 });
  expect(prefetch).not.toHaveBeenCalled();
  expect(idle).not.toHaveBeenCalled();

  vi.useRealTimers();
  act(() => useEventStore.getState().setActiveSection("memory"));
  expect(await screen.findByText("Requested memory")).toBeTruthy();
  expect(loads.memory).toBe(1);
  expect(loads.settings).toBe(0);
  client.clear();
});
