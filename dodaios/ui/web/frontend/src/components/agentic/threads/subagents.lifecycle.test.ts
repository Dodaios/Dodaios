import { describe, expect, it } from "vitest";
import { EMPTY_TIMELINE, reduceEvent, reduceEvents, type TurnItem } from "@/components/agentchat/reduce";
import type { AgentChatEvent } from "@/lib/agentChatApi";
import { listSubagents, mergeDiscovered, subagentCounts, type DiscoveredAgent } from "./subagents";

const event = (kind: string, payload: Record<string, unknown>, ts: number): AgentChatEvent =>
  ({ seq: ts, ts_ms: ts, kind, payload });
const started = event("turn_started", { turn_id: "turn", runner: "codex-cli" }, 1000);
const spawn = (id: string, ts: number, parent = "") => [
  event("tool_call", { turn_id: "turn", agent_id: parent, call_id: id, name: "spawn_agent", input: { prompt: "Inspect files" } }, ts),
  event("subagent_started", { turn_id: "turn", agent_id: id, thread_id: id, background: true }, ts + 1),
];
const switched = (ts = 3000, from = "codex-cli", to = "devin-cli") => event("runner_switched", {
  from_runner: from, to_runner: to, reason: "limit",
}, ts);
const discovered = (id: string, overrides: Partial<DiscoveredAgent> = {}): DiscoveredAgent => ({
  thread_id: id, parent_thread_id: "root", nickname: id, role: "", path: "", runner: "codex-cli",
  started_ms: 1500, updated_ms: 2000, status: "running", summary: "", events: [], ...overrides,
});

describe("sub-agent lifetime at a runner boundary", () => {
  it.each([
    ["codex-cli", "devin-cli"], ["claude-cli", "grok-cli"],
    ["agy-cli", "opencode-cli"], ["grok-cli", "grok-cli"],
  ])("settles old work during %s -> %s while the parent continues", (from, to) => {
    const timeline = reduceEvents(EMPTY_TIMELINE, [
      event("turn_started", { turn_id: "turn", runner: from }, 1000),
      ...spawn("old", 1500), ...spawn("nested", 1600, "old"), ...spawn("finished", 1700),
      event("subagent_finished", { turn_id: "turn", agent_id: "finished", status: "done", summary: "Checked" }, 2000),
      switched(3000, from, to),
    ]);
    expect(listSubagents(timeline.items).map(({ id, status }) => [id, status]))
      .toEqual([["old", "stopped"], ["nested", "stopped"], ["finished", "done"]]);
    expect(timeline.items[0]).toMatchObject({ status: "running", durationMs: null });
    expect(listSubagents(timeline.items)[0].finishedMs).toBe(3000);
    expect(timeline.items[1]).toMatchObject({ type: "notice", kind: "runner_switched" });

    const continued = reduceEvents(timeline, spawn("new", 4000));
    expect(subagentCounts(listSubagents(continued.items))).toMatchObject({ total: 4, running: 1 });
    expect(listSubagents(continued.items).at(-1)?.id).toBe("new");
  });

  it("settles spawn calls without lifecycle events or a final answer", () => {
    const timeline = reduceEvents(EMPTY_TIMELINE, [started,
      event("tool_call", { turn_id: "turn", call_id: "raw", name: "delegate_task", input: { prompt: "Inspect" } }, 1500),
      switched(),
    ]);
    expect(listSubagents(timeline.items)[0]).toMatchObject({ status: "stopped", finishedMs: 3000 });
  });

  it.each([false, true])("stops discovered children even when the snapshot arrived before the switch: %s", (before) => {
    let timeline = reduceEvents(EMPTY_TIMELINE, [started]);
    const rows = [discovered("old"), discovered("nested", { parent_thread_id: "old", started_ms: 1600 })];
    if (before) timeline = { ...timeline, items: mergeDiscovered(timeline.items, rows, "root") };
    timeline = reduceEvent(timeline, switched());
    const items = mergeDiscovered(timeline.items, rows, "root");
    expect(listSubagents(items).map(({ status }) => status)).toEqual(["stopped", "stopped"]);
    expect(listSubagents(items).map(({ finishedMs }) => finishedMs)).toEqual([3000, 3000]);
    const withNew = mergeDiscovered(items, [discovered("new", { started_ms: 4000, updated_ms: 4500 })], "root");
    expect(subagentCounts(listSubagents(withNew))).toMatchObject({ total: 3, running: 1 });
    const withResult = mergeDiscovered(withNew, [discovered("old", { status: "done", summary: "Recovered result", updated_ms: 2900 })], "root");
    expect(listSubagents(withResult)[0]).toMatchObject({ status: "done", summary: "Recovered result" });
  });

  it.each(["error", "cancelled", "done"])("stops newly discovered nested work after a %s turn", (status) => {
    const timeline = reduceEvents(EMPTY_TIMELINE, [started,
      event("turn_finished", { turn_id: "turn", status, error: "Usage limit reached", duration_ms: 2000 }, 3000),
    ]);
    const items = mergeDiscovered(timeline.items, [
      discovered("old", { status: "done", summary: "Parent result" }),
      discovered("nested", { parent_thread_id: "old", started_ms: 1600 }),
    ], "root");
    expect(listSubagents(items).map(({ status }) => status)).toEqual(["done", "stopped"]);
    expect(subagentCounts(listSubagents(items)).running).toBe(0);
  });

  it("leaves completed turns unchanged when switching the next request", () => {
    const timeline = reduceEvents(EMPTY_TIMELINE, [started, ...spawn("old", 1500),
      event("turn_finished", { turn_id: "turn", status: "error", duration_ms: 1000 }, 2000),
    ]);
    const after = reduceEvent(timeline, switched());
    expect(after.items[0]).toBe(timeline.items[0]);
    expect((after.items[0] as TurnItem).status).toBe("error");
  });
});
