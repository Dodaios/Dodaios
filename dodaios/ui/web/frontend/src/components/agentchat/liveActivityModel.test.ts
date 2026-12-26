import { describe, expect, it } from "vitest";
import { EMPTY_TIMELINE, reduceEvents, type TurnItem } from "./reduce";
import { activityInfo, liveActivities } from "./liveActivityModel";

function ev(kind: string, seq: number, data: Record<string, unknown> = {}) {
  return { kind, seq, ts_ms: seq * 100, payload: { turn_id: "a", ...data } };
}
function turn(...events: ReturnType<typeof ev>[]) {
  return reduceEvents(EMPTY_TIMELINE, [ev("turn_started", 1, { model: "m", provider: "p" }), ...events])
    .items.find(item => item.type === "turn") as TurnItem;
}
const call = ev("tool_call", 2, { call_id: "c", name: "RunCommand", input: { command: "npm test --token abc123" } });
const launch = ev("tool_result", 3, { call_id: "c", output: "spawned" });
const row = { id: "s", call_id: "c", text: "Build", kind: "shell", pid: 123 };
const tasks = ev("background_tasks", 4, { tasks: [row, row, { id: "m", text: "Watch", kind: "monitor" }] });
const ended = ev("background_tasks", 5, { tasks: [], ended: [{ id: "s", status: "failed", exit_code: 3 }] });

describe("live activities", () => {
  it("counts a detached shell once and preserves confirmed outcomes through replay", () => {
    const active = liveActivities(turn(call, launch, tasks));
    expect(active.map(a => a.kind)).toEqual(["shell", "monitor"]);
    expect(active[0]).toMatchObject({ status: "running", pid: 123, command: "npm test --•••" });
    expect(active[0].output).toBeUndefined();
    const history = liveActivities(turn(call, launch, tasks, ended, tasks));
    expect(history[0]).toMatchObject({ status: "failed", exitCode: 3, endedMs: 500 });
    expect(history[1].status).toBe("unknown");
  });

  it("bounds and masks streams, rejects invalid progress and ignores late output", () => {
    const stream = ev("tool_output", 3, { call_id: "c", progress: 50, output: "x".repeat(30000) + " password=private" });
    const [active] = liveActivities(turn(call, stream, ev("tool_output", 4, { call_id: "c", progress: 120 })));
    expect(active.progress).toBe(50);
    expect(active.output!.length).toBeLessThanOrEqual(16384);
    expect(active.output).not.toContain("private");
    const result = ev("tool_result", 5, { call_id: "c", output: "ok", exit_code: 0 });
    expect(liveActivities(turn(call, result, stream))[0]).toMatchObject({ output: "ok", status: "finished", exitCode: 0 });
  });

  it("isolates nested tasks and hides live status while disconnected or after closing", () => {
    const child = ev("subagent_started", 2, { agent_id: "spawn", description: "Review" });
    const nested = ev("background_tasks", 5, { agent_id: "spawn", tasks: [row] });
    const state = turn(child, tasks, nested);
    const all = liveActivities(state);
    expect(all.filter(a => a.kind === "shell")).toHaveLength(2);
    expect(all.find(a => a.parent === "Review")?.kind).toBe("shell");
    expect(new Set(all.map(a => a.id)).size).toBe(all.length);
    expect(liveActivities(state, true).some(a => a.status === "running")).toBe(false);
    expect(liveActivities(turn(tasks, ev("turn_finished", 6, { status: "done" }))).every(a => a.status === "unknown")).toBe(true);
  });

  it("keeps a nested wait local and shows exit evidence after the process ends", () => {
    const outer = ev("subagent_started", 2, { agent_id: "agent", description: "Outer" });
    const child = ev("subagent_started", 3, { agent_id: "child", parent_agent_id: "agent", description: "Inner" });
    const wait = ev("background_wait", 4, { agent_id: "child", tasks: ["Build"] });
    const state = turn(outer, child, wait);
    expect(state.waitingOn).toBeUndefined();
    expect(liveActivities(state)[1]).toMatchObject({ status: "waiting", parent: "Outer", detail: "Build" });
    const failure = ev("tool_result", 6, { call_id: "c", exit_code: 3, output: "test failed" });
    expect(liveActivities(turn(call, tasks, ended, failure))[0]).toMatchObject({ output: "test failed", status: "failed" });
    expect(liveActivities(turn(call, failure))[0].status).toBe("failed");
  });

  it("offers a stop only on explicitly controllable live rows within the active host", () => {
    const start = ev("background_tasks", 4, { tasks: [{ ...row, can_stop: true }] });
    expect(liveActivities(turn(start))[0].stopId).toBe("s");
    expect(liveActivities(turn(tasks))[0].stopId).toBeUndefined();
    expect(liveActivities(turn(start, ended))[0].stopId).toBeUndefined();
    expect(liveActivities(turn(start), true)[0].stopId).toBeUndefined();
  });

  it("deduplicates named waits and does not infer a process from text", () => {
    const state = turn(tasks, ev("background_wait", 6, { tasks: ["Build", "Queue", "Queue"] }));
    expect(liveActivities(state).map(a => a.text)).toEqual(["Build", "Watch", "Queue"]);
    expect(liveActivities(turn(ev("assistant_text", 2, { text: "3 shells" })))).toEqual([]);
  });
});

describe("activity details across updates", () => {
  it("uses the current turn context and only shows metered prices", () => {
    const snapshot = turn(call, ev("usage_delta", 3, {
      context: { model: "changed", used: 240, window: 1000 },
      usage: { input_tokens: 40, output_tokens: 5, cached_input_tokens: 10 },
    }));
    expect(activityInfo({ ...snapshot, permissionMode: "plan", cwd: "project", costUsd: 2, billedViaKey: true }))
      .toMatchObject({ model: "changed", contextPercent: 24, tokens: 45, cwd: "project", permissionMode: "plan", costUsd: 2 });
    expect(activityInfo({ ...snapshot, costUsd: 2, billedViaKey: false }).costUsd).toBeUndefined();
  });

  it("tracks queue, pause, wait dependencies, output and timeout without claiming success", () => {
    const update = (seq: number, status: string) => ev("background_tasks", seq, {
      tasks: [{ ...row, status, waiting_for: "Review", progress: 13, output: "working", stderr: "password=secret" }],
    });
    for (const status of ["queued", "paused", "waiting"]) {
      expect(liveActivities(turn(call, launch, update(4, status)))[0]).toMatchObject({
        status, progress: 13, output: "working", waitingFor: "Review", stderr: "•••",
      });
    }
    const finish = ev("background_tasks", 6, { tasks: [], ended: [{ id: row.id, status: "timeout", stderr: "time limit" }] });
    const [closed] = liveActivities(turn(call, launch, update(4, "queued"), update(5, "running"), finish));
    expect(closed).toMatchObject({ status: "timeout", output: "working", stderr: "time limit", lastMs: 600 });
    expect(closed.progress).toBeUndefined();
  });

  it("restores status on reconnect and respects terminal stderr and truncation", () => {
    const stream = ev("tool_output", 3, { call_id: "c", output: "still running", stderr: "notice", status: "paused", truncated: true });
    const snapshot = turn(call, stream);
    expect(liveActivities(snapshot, true)[0].status).toBe("disconnected");
    expect(liveActivities(snapshot)[0]).toMatchObject({ status: "paused", truncated: true, stderr: "notice" });
    const end = ev("tool_result", 4, { call_id: "c", status: "cancelled", is_error: true, stderr: "cancelled" });
    expect(liveActivities(turn(call, stream, end))[0]).toMatchObject({ status: "cancelled", stderr: "cancelled" });
  });
});

it("joins an agent to its task and clears dependencies and control on timeout", () => {
  const agent = ev("subagent_started", 2, { agent_id: "a1", description: "Test", background: true });
  const queued = ev("background_tasks", 3, { tasks: [
    { id: "job", kind: "agent", agent_id: "a1", text: "Test", status: "queued", waiting_for: "Build", can_stop: true },
  ] });
  expect(liveActivities(turn(agent, queued))).toEqual([
    expect.objectContaining({ status: "queued", waitingFor: "Build", stopId: "job" }),
  ]);
  const end = ev("background_tasks", 4, { tasks: [], ended: [{ id: "job", status: "timeout" }] });
  expect(liveActivities(turn(agent, queued, end))[0]).toMatchObject({
    status: "timeout", waitingFor: undefined, stopId: undefined, endedMs: 400,
  });
});
