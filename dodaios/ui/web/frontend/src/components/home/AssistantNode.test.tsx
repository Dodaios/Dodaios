import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, beforeAll, expect, it, vi } from "vitest";

import { EMPTY_TIMELINE, reduceEvent } from "@/components/agentchat/reduce";
import { receiveNodeChange } from "@/components/nodes/live/receive";
import { useNodeLive } from "@/components/nodes/live/liveStore";
import { NodePeekHost } from "@/components/nodes/peek/NodePeekHost";
import { nodesResponse, typedNodeCard } from "@/components/nodes/testCards";
import { useAgentChatStore } from "@/store/agentChat";
import { useAssistantPanelStore } from "@/store/assistantPanel";
import { useNodePeek } from "@/store/nodePeek";
import { HomeView } from "@/views/HomeView";

// Load the real editor chunk outside the live opening window on slower machines.
beforeAll(async () => { await import("@/components/nodes/peek/NodePeekWindow"); }, 120_000);

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  useNodePeek.setState({ peek: null, lender: null, touched: {} });
  useNodeLive.setState({ nodes: {}, refs: {}, autoOpened: {}, suppressed: {} });
  useAgentChatStore.setState({ timeline: EMPTY_TIMELINE, activeSessionId: null });
});

it("keeps a single node preview in the actual assistant chat and opens the live editor beside it", async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const node = typedNodeCard("a0123456789b", { type: "data", title: "Weekly growth" });
  const report = { kind: "report", text: node.title, artifact: node.key, node_type: node.type };
  const change = {
    node_id: node.id, ref: node.key, slug: node.slug, title: node.title, node_type: node.type,
    action: "create", version: 1, author_kind: "assistant", author_id: "lead", session_id: "home",
  };
  // The visibility check needs a real layout box. jsdom reports zero for every element.
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 1200, 800));
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const data = url === "/api/nodes" ? nodesResponse([], {}, [node]) : {};
    return new Response(JSON.stringify(data), { status: 200 });
  }));
  useAssistantPanelStore.setState({ open: false });
  useNodePeek.setState({ peek: null, chatOpen: true });
  useAgentChatStore.setState({
    timeline: EMPTY_TIMELINE, activeSessionId: "home", opening: false, surface: "jarvis",
    loadCatalog: async () => {}, loadSessions: async () => {},
  });
  let seq = 0;
  const emit = (kind: string, payload: Record<string, unknown>) => {
    const event = { kind, payload, seq: ++seq, ts_ms: Date.now() };
    useAgentChatStore.setState(state => ({ timeline: reduceEvent(state.timeline, event) }));
  };
  emit("user_message", { text: "Make a dashboard" });
  emit("turn_started", { turn_id: "t" });
  const mount = () => render(<QueryClientProvider client={client}><HomeView /><NodePeekHost /></QueryClientProvider>);
  const view = mount();
  await screen.findByText("Make a dashboard", {}, { timeout: 60_000 });
  act(() => {
    receiveNodeChange(change, client);
    emit("notice", report);
  });
  expect(screen.getByTestId("page-card").getAttribute("data-building")).toBe("true");
  const panel = await screen.findByTestId("node-peek-window", {}, { timeout: 20_000 });
  expect(panel.getAttribute("data-auto")).toBe("true");
  expect(useNodePeek.getState().peek?.live).toEqual({ nodeId: node.id, nodeType: "data" });
  const chat = within(panel).getByTestId("node-peek-chat");
  expect(chat.compareDocumentPosition(within(panel).getByTestId("node-peek-stage")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  // The host moves the existing conversation into the split after its first paint.
  await within(chat).findByTestId("page-card", {}, { timeout: 5000 });
  for (let version = 2; version <= 4; version++) {
    act(() => {
      receiveNodeChange({ ...change, action: "update", version, previous_version: version - 1 }, client);
      emit("notice", report);
    });
    expect(screen.getAllByTestId("page-card")).toHaveLength(1);
    expect(screen.getByTestId("node-peek-window")).toBe(panel);
  }
  act(() => {
    emit("assistant_text", { turn_id: "t", text: "Ready." });
    emit("turn_finished", { turn_id: "t", status: "done" });
  });
  expect(within(chat).getByTestId("page-card-title").textContent).toContain(node.title);
  expect(screen.queryByTestId("page-card-building")).toBeNull();
  expect(screen.queryByTestId("chat-media")).toBeNull();

  // Reopening a settled conversation restores the card without starting a second build.
  act(() => useNodePeek.getState().close());
  view.unmount();
  useNodeLive.setState({ nodes: {}, refs: {}, autoOpened: {}, suppressed: {} });
  mount();
  expect((await screen.findByTestId("page-card-title")).textContent).toContain(node.title);
  expect(screen.getAllByTestId("page-card")).toHaveLength(1);
  expect(useNodePeek.getState().peek).toBeNull();
}, 90_000);
