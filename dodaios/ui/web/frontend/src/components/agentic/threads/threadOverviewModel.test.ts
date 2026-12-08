import { describe, expect, it } from "vitest";
import type { PlanView } from "@/components/agentchat/agentPlan";
import { EMPTY_TIMELINE, reduceEvents, type TimelineItem } from "@/components/agentchat/reduce";
import { OVERVIEW_SPACE_PX, currentPlan, editedFiles, editedTotals, folderName, overviewFit } from "./threadOverviewModel";

let seq = 0;
const event = (kind: string, payload: Record<string, unknown>, ts = 1000) => ({ seq: (seq += 1), ts_ms: ts, kind, payload });

function edit(call: string, path: string, before: string, after: string, ts: number, failed = false) {
  return [
    event("tool_call", { turn_id: "t1", call_id: call, name: "Edit", input: { file_path: path, old_string: before, new_string: after } }, ts),
    event("tool_result", { turn_id: "t1", call_id: call, output: failed ? "no match" : "ok", is_error: failed, duration_ms: 5 }, ts + 5),
  ];
}

function thread(...calls: ReturnType<typeof edit>): TimelineItem[] {
  seq = 0;
  return reduceEvents(EMPTY_TIMELINE, [
    event("user_message", { text: "fix it" }),
    event("turn_started", { turn_id: "t1", provider: "claude-api", model: "", effort: "high", runner: "claude-cli" }),
    ...calls,
  ]).items;
}

describe("editedFiles", () => {
  it("lists every file the agent edited once, the one it changed last on top, with the lines of all its edits", () => {
    const files = editedFiles(thread(
      ...edit("c1", "/repo/src/login.ts", "a", "b\nc", 1100),
      ...edit("c2", "/repo/src/menu.ts", "x", "y", 1200),
      ...edit("c3", "/repo/src/login.ts", "c", "d", 1300),
    ));
    expect(files.map((file) => file.path)).toEqual(["/repo/src/login.ts", "/repo/src/menu.ts"]);
    expect(files[0].files).toHaveLength(2);
    expect(files[0]).toMatchObject({ added: 3, removed: 2, atMs: 1300 });
    expect(editedTotals(files)).toEqual({ added: 4, removed: 3 });
  });

  it("leaves out an edit that failed and a call that edits nothing", () => {
    seq = 0;
    const items = thread(
      ...edit("c1", "/repo/a.ts", "a", "b", 1100, true),
      event("tool_call", { turn_id: "t1", call_id: "c2", name: "Read", input: { file_path: "/repo/b.ts" } }, 1200),
      event("tool_result", { turn_id: "t1", call_id: "c2", output: "code", is_error: false, duration_ms: 5 }, 1205),
    );
    expect(editedFiles(items)).toEqual([]);
  });

  it("reads the same file named with and without a leading ./ as one", () => {
    const files = editedFiles(thread(...edit("c1", "./src/a.ts", "a", "b", 1100), ...edit("c2", "src/a.ts", "b", "c", 1200)));
    expect(files).toHaveLength(1);
    expect(files[0].files).toHaveLength(2);
  });

  it("counts what a sub-agent edited as the thread's work", () => {
    const items = thread();
    const turn = items.find((item) => item.type === "turn");
    if (turn?.type !== "turn") throw new Error("no turn");
    const inner = thread(...edit("c9", "/repo/src/deep.ts", "a", "b", 1500)).find((item) => item.type === "turn");
    if (inner?.type !== "turn") throw new Error("no inner turn");
    turn.blocks.push({
      kind: "tool", callId: "spawn", name: "Task", input: {}, output: null, isError: false, durationMs: null, approval: null, startedMs: 1400,
      subagent: { blocks: inner.blocks } as never,
    });
    expect(editedFiles(items).map((file) => file.path)).toEqual(["/repo/src/deep.ts"]);
  });
});

describe("currentPlan", () => {
  const view = (texts: string[]): PlanView => ({ items: texts.map((text, index) => ({ id: String(index), text, status: "pending" })), changes: [], fresh: false });

  it("is the list after the agent's newest list call", () => {
    const views = new Map([["c1", view(["draft"])], ["c2", view(["draft", "review"])]]);
    expect(currentPlan(views)?.items.map((item) => item.text)).toEqual(["draft", "review"]);
  });

  it("is nothing without a list, or once the agent cleared it", () => {
    expect(currentPlan(new Map())).toBeNull();
    expect(currentPlan(new Map([["c1", view(["draft"])], ["c2", view([])]]))).toBeNull();
  });
});

describe("folderName", () => {
  it("is the folder's last part, on either kind of path", () => {
    expect(folderName("/Users/u/code/app/")).toBe("app");
    expect(folderName("C:\\code\\app")).toBe("app");
    expect(folderName("")).toBe("");
  });
});

describe("overviewFit", () => {
  it("keeps the conversation in the middle of a wide column", () => {
    expect(overviewFit(1600)).toEqual({ beside: true, inset: 0 });
  });

  it("moves the conversation over only as far as the card needs", () => {
    const fit = overviewFit(1200);
    expect(fit.beside).toBe(true);
    expect(fit.inset).toBeGreaterThan(0);
    expect(fit.inset).toBeLessThan(OVERVIEW_SPACE_PX);
    // The conversation's right edge ends where the card's room begins.
    expect((1200 - fit.inset) / 2 + 768 / 2).toBe(1200 - OVERVIEW_SPACE_PX);
  });

  it("never takes more than the card's own room", () => {
    expect(overviewFit(900).inset).toBe(OVERVIEW_SPACE_PX);
  });

  it("opens over the conversation where beside it would leave too little to read", () => {
    expect(overviewFit(700)).toEqual({ beside: false, inset: 0 });
    expect(overviewFit(0)).toEqual({ beside: false, inset: 0 });
  });
});
