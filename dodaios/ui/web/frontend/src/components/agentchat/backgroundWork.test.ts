import { describe, expect, it } from "vitest";
import { backgroundTasksFrom, runningBackgroundTasks, waitsInBackground } from "./backgroundWork";
import { EMPTY_TIMELINE, reduceEvents, type TimelineItem } from "./reduce";

let seq = 0;
const event = (kind: string, payload: Record<string, unknown>, ts: number) => ({ seq: (seq += 1), ts_ms: ts, kind, payload });

function thread(...events: ReturnType<typeof event>[]): TimelineItem[] {
  return reduceEvents(EMPTY_TIMELINE, [
    event("user_message", { text: "run the tests" }, 1000),
    event("turn_started", { turn_id: "t1", provider: "claude-api", model: "", effort: "high", runner: "claude-cli" }, 1000),
    ...events,
  ]).items;
}

const tasks = (list: unknown[], ts: number) => event("background_tasks", { turn_id: "t1", tasks: list }, ts);

describe("backgroundTasksFrom", () => {
  it("reads the list and keeps when a task was first named", () => {
    const first = backgroundTasksFrom([{ id: "b1", text: " pytest ", kind: "shell" }], 2000);
    expect(first).toEqual([{ id: "b1", text: "pytest", kind: "shell", sinceMs: 2000 }]);
    const next = backgroundTasksFrom([{ id: "b1", text: "pytest", kind: "shell" }, { id: "a1", text: "Review", kind: "agent", agent_id: "call-1" }], 5000, first);
    expect(next).toEqual([
      { id: "b1", text: "pytest", kind: "shell", sinceMs: 2000 },
      { id: "a1", text: "Review", kind: "agent", agentId: "call-1", sinceMs: 5000 },
    ]);
  });

  it("drops what is no task and reads an unknown kind as a plain task", () => {
    expect(backgroundTasksFrom([null, "x", { id: "", text: "a" }, { id: "b", text: " " }, { id: "c", text: "Watch", kind: "future_kind" }], 1))
      .toEqual([{ id: "c", text: "Watch", kind: "task", sinceMs: 1 }]);
    expect(backgroundTasksFrom("nothing", 1)).toEqual([]);
  });
});

describe("runningBackgroundTasks", () => {
  it("lists what runs beside the agent while it still works", () => {
    const items = thread(tasks([{ id: "b1", text: "Run the full test suite", kind: "shell" }], 2000));
    expect(runningBackgroundTasks(items)).toEqual([{ id: "b1", text: "Run the full test suite", kind: "shell", sinceMs: 2000 }]);
  });

  it("follows the list as tasks start and end", () => {
    const items = thread(
      tasks([{ id: "b1", text: "pytest", kind: "shell" }], 2000),
      tasks([{ id: "b1", text: "pytest", kind: "shell" }, { id: "m1", text: "Watch CI", kind: "task" }], 3000),
      tasks([{ id: "m1", text: "Watch CI", kind: "task" }], 4000),
    );
    expect(runningBackgroundTasks(items)).toEqual([{ id: "m1", text: "Watch CI", kind: "task", sinceMs: 3000 }]);
  });

  it("adds what a waiting turn names beyond its own tasks, once", () => {
    const items = thread(
      tasks([{ id: "b1", text: "pytest", kind: "shell" }], 2000),
      event("background_wait", { turn_id: "t1", tasks: ["pytest", "Reviewer", "Reviewer"] }, 3000),
    );
    expect(runningBackgroundTasks(items).map((task) => [task.text, task.kind])).toEqual([["pytest", "shell"], ["Reviewer", "task"]]);
    const turn = items.find((item) => item.type === "turn");
    expect(turn?.type === "turn" && waitsInBackground(turn)).toBe(true);
  });

  it("names a wait from a runner that lists no tasks of its own", () => {
    const items = thread(event("background_wait", { turn_id: "t1", tasks: ["background work"] }, 3000));
    expect(runningBackgroundTasks(items).map((task) => task.text)).toEqual(["background work"]);
  });

  it("is empty once the turn is over, and for a sub-agent's own list", () => {
    const over = thread(
      tasks([{ id: "b1", text: "pytest", kind: "shell" }], 2000),
      event("turn_finished", { turn_id: "t1", status: "done", duration_ms: 10, usage: null, error: null }, 4000),
    );
    expect(runningBackgroundTasks(over)).toEqual([]);
    const child = thread(event("background_tasks", { turn_id: "t1", agent_id: "call-9", tasks: [{ id: "b1", text: "pytest", kind: "shell" }] }, 2000));
    expect(runningBackgroundTasks(child)).toEqual([]);
    expect(runningBackgroundTasks([])).toEqual([]);
  });
});
