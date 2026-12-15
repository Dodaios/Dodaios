import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { AgentChatEvent } from "@/lib/agentChatApi";
import { useSubagentDiscovery, useSubagentTranscript } from "./useSubagentDiscovery";
import { listSubagents, mergeDiscovered, withTranscript, type DiscoveredAgent } from "./subagents";
import { EMPTY_TIMELINE, reduceEvents } from "@/components/agentchat/reduce";

const parent = reduceEvents(EMPTY_TIMELINE, [
  { seq: 1, ts_ms: 10, kind: "turn_started", payload: { turn_id: "main" } } as AgentChatEvent,
]).items;

const child: DiscoveredAgent = {
  thread_id: "worker/1", parent_thread_id: "root", nickname: "Worker", role: "", path: "",
  prompt: "Check the plan", started_ms: 100, updated_ms: 102, status: "running", summary: "", events: [],
};

const answer = (text: string): AgentChatEvent => ({
  seq: 1, ts_ms: 102, kind: "assistant_text", payload: { text, message_id: "answer" },
} as AgentChatEvent);

function response(row: DiscoveredAgent) {
  return { ok: true, json: async () => ({ agents: [row] }) } as Response;
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("revalidates once if the parent finishes while the child's first detailed read is still pending", async () => {
  let settle!: (response: Response) => void;
  let details = 0;
  let side = child;
  vi.stubGlobal("fetch", async (input: string) => {
    if (input.endsWith("?summary=true")) return response(side);
    expect(input).toContain("?thread_id=worker%2F1");
    details++;
    if (details === 1) return new Promise<Response>((resolve) => { settle = resolve; });
    return response({ ...side, events: [answer("Final report")] });
  });
  const { result, rerender } = renderHook(({ running }) => {
    const discovery = useSubagentDiscovery("session", "root", true, running);
    const [entry] = listSubagents(mergeDiscovered(parent, discovery.rows, "root"));
    const detail = useSubagentTranscript(discovery, entry ?? null);
    return withTranscript(entry ?? null, detail.data);
  }, { initialProps: { running: true } });
  await waitFor(() => expect(details).toBe(1));
  expect(result.current?.prompt).toBe(child.prompt);
  side = { ...child, updated_ms: 104, status: "done", summary: "Final report" };
  rerender({ running: false });
  await waitFor(() => expect(result.current?.status).toBe("done"));
  await act(async () => settle(response({ ...child, events: [answer("Obsolete provisional words")] })));
  await waitFor(() => expect(result.current?.blocks).toMatchObject([{ text: "Final report" }]));
  expect(details).toBe(2);
  expect(result.current?.status).toBe("done");
});

it("does no work for hidden surfaces or runners without transcript discovery", async () => {
  const request = vi.fn(async () => response(child));
  vi.stubGlobal("fetch", request);
  const { rerender } = renderHook(({ session, visible }) =>
    useSubagentDiscovery(session, "root", visible, true), { initialProps: { session: "", visible: true } });
  rerender({ session: "parent", visible: false });
  expect(request).not.toHaveBeenCalled();
  rerender({ session: "parent", visible: true });
  await waitFor(() => expect(request).toHaveBeenCalledTimes(1));
});

it("invalidates an empty discovery list on the first streamed spawn but not on every token", async () => {
  let rows: DiscoveredAgent[] = [];
  const request = vi.fn(async () => ({ ok: true, json: async () => ({ agents: rows }) } as Response));
  vi.stubGlobal("fetch", request);
  const { result, rerender } = renderHook(({ items }) =>
    useSubagentDiscovery("parent", "root", true, true, items), { initialProps: { items: parent } });
  await waitFor(() => expect(result.current.source.client.isFetching()).toBe(0));
  expect(request).toHaveBeenCalledTimes(1);
  rows = [child];
  const events: AgentChatEvent[] = [
    { seq: 1, ts_ms: 10, kind: "turn_started", payload: { turn_id: "main" } },
    { seq: 2, ts_ms: 11, kind: "subagent_started", payload: {
      turn_id: "main", agent_id: "launch", thread_id: child.thread_id,
    } },
  ];
  rerender({ items: reduceEvents(EMPTY_TIMELINE, events).items });
  expect(request).toHaveBeenCalledTimes(2);
  await waitFor(() => expect(result.current.rows).toHaveLength(1));
  for (let seq = 3; seq < 8; seq++) {
    events.push({ seq, ts_ms: 12, kind: "assistant_text", payload: { turn_id: "main", text: "next" } });
    rerender({ items: reduceEvents(EMPTY_TIMELINE, events).items });
  }
  expect(request).toHaveBeenCalledTimes(2);
});

it("checks again after a pending initial summary when the parent stops", async () => {
  let settle!: (response: Response) => void;
  let reads = 0;
  vi.stubGlobal("fetch", () => {
    reads++;
    if (reads === 1) return new Promise<Response>((resolve) => { settle = resolve; });
    return Promise.resolve(response({ ...child, status: "done", updated_ms: 110 }));
  });
  const { result, rerender } = renderHook(({ running }) =>
    useSubagentDiscovery("parent", "root", true, running), { initialProps: { running: true } });
  rerender({ running: false });
  await act(async () => settle(response(child)));
  await waitFor(() => expect(result.current.rows[0]?.status).toBe("done"));
  expect(reads).toBe(2);
});


it("does not start another scan when the user returns before a summary is ready", async () => {
  let finish!: (value: Response) => void;
  const request = vi.fn(() => new Promise<Response>((resolve) => { finish = resolve; }));
  vi.stubGlobal("fetch", request);
  const { result, rerender } = renderHook(({ id }) =>
    useSubagentDiscovery(id, "root", true, false), { initialProps: { id: "parent" } });
  rerender({ id: "" });
  rerender({ id: "parent" });
  expect(request).toHaveBeenCalledOnce();
  await act(async () => finish(response(child)));
  await waitFor(() => expect(result.current.rows[0].prompt).toBe(child.prompt));
  rerender({ id: "" });
  rerender({ id: "parent" });
  expect(request).toHaveBeenCalledOnce();
  expect(result.current.rows[0].thread_id).toBe(child.thread_id);
});
