import { describe, expect, it } from "vitest";

import { assignLines, rankOrders, tourOrder } from "./assign";
import { FixtureOrders } from "./fixture";
import { evidenceOf, leadArtifact, pieceKind, revisionDiff, runnablePage, verdictOf, type FactoryOrder } from "./orders";
import { mergeReadings } from "./useFactoryOrders";

function order(id: string, over: Partial<FactoryOrder> = {}): FactoryOrder {
  return {
    session_id: id, code: id.slice(0, 6), title: `Order ${id}`, provider: "claude-api", agent: "claude", agent_label: "Agent", model: "",
    folder: "project", started_by: "", running: true, updated_ms: 1000,
    order: { turn_id: `${id}-t1`, number: 1, text: "Do the thing", started_ms: 900 },
    state: "working", waiting_on: [], question: null, revisions: 0, files: 0, revision: null, lineage: [], changed: [],
    check: null, checks: 0, artifacts: [], finished: null, seq: 10, ...over,
  };
}

const edit = (id: string, number: number, path = "src/app.ts") => ({
  id, number, call_id: `call-${id}`, tool: "Edit", input: { file_path: path, old_string: "const a = 1;", new_string: "const a = 2;\nconst b = 3;" },
  path, at_ms: 1000 + number, by_subagent: false,
});

describe("what the line may show of an order", () => {
  it("has no evidence for a thread without a turn", () => {
    expect(evidenceOf(order("a", { order: null, state: "idle" }))).toBeNull();
  });

  it("names the order by thread and turn, so a new turn is a new order", () => {
    expect(evidenceOf(order("a"))?.orderId).toBe("a:a-t1");
  });

  it("counts a check as current only when it ran after the latest change", () => {
    const check = { id: "c1", command: "pytest", kind: "test" as const, passed: true, summary: "3 passed", at_ms: 5, revision: 1 };
    expect(evidenceOf(order("a", { revisions: 1, revision: edit("r1", 1), check }))?.check?.current).toBe(true);
    expect(evidenceOf(order("a", { revisions: 2, revision: edit("r2", 2), check }))?.check?.current).toBe(false);
  });

  it("takes the backend's word on whether a check is current, when it gives one", () => {
    const check = { id: "c1", command: "pytest", kind: "test" as const, passed: true, summary: "3 passed", at_ms: 5, revision: 0 };
    // Two files written by a command after which the check ran: no counted change, still current.
    expect(evidenceOf(order("a", { revisions: 2, revision: edit("r2", 2), check: { ...check, current: true } }))?.check?.current).toBe(true);
    expect(evidenceOf(order("a", { revisions: 0, check: { ...check, current: false } }))?.check?.current).toBe(false);
  });

  it("never counts a check as passed whose outcome could not be read", () => {
    const unread = { id: "c1", command: "python -m pytest", kind: "test" as const, passed: null, summary: "", at_ms: 5, revision: 0 };
    expect(verdictOf(unread)).toBe("unread");
    expect(evidenceOf(order("a", { check: unread }))?.check?.passed).toBe(false);
    expect(verdictOf({ ...unread, passed: true })).toBe("passed");
    expect(verdictOf({ ...unread, passed: false })).toBe("failed");
  });

  it("shows a file written by a command with the lines Git reports", () => {
    const disk = {
      ...edit("r-disk", 1, "textutil.py"), tool: "Bash", input: {}, source: "disk" as const, added: 1, removed: 1, created: false,
      lines: [{ kind: "del" as const, text: "return text" }, { kind: "add" as const, text: "return text.upper()" }],
    };
    const diff = revisionDiff(disk);
    expect([diff.name, diff.added, diff.removed]).toEqual(["textutil.py", 1, 1]);
    expect(diff.lines.map((line) => line.kind)).toEqual(["del", "add"]);
  });

  it("is delivered only in the delivered state", () => {
    expect(evidenceOf(order("a", { state: "stopped" }))?.delivered).toBe(false);
    expect(evidenceOf(order("a", { state: "delivered" }))?.delivered).toBe(true);
  });

  it("lets a produced picture or model stand for the order, and a model before a picture", () => {
    const image = { id: "i", kind: "image" as const, name: "a.png", path: "a.png", size: 9, modified_ms: 7, url: "/i" };
    const model = { id: "m", kind: "model" as const, name: "a.glb", path: "a.glb", size: 9, modified_ms: 8, url: "/m" };
    const page = { id: "p", kind: "page" as const, name: "a.html", path: "a.html", size: 9, modified_ms: 9, url: "/p" };
    expect(pieceKind(order("a", { revision: edit("r1", 1) }))).toBe("code");
    expect(pieceKind(order("a", { artifacts: [page] }))).toBe("code");
    expect(runnablePage(order("a", { artifacts: [page] }))?.id).toBe("p");
    expect(pieceKind(order("a", { artifacts: [image] }))).toBe("image");
    expect(leadArtifact(order("a", { artifacts: [image, model] }))?.id).toBe("m");
    expect(evidenceOf(order("a", { artifacts: [image], revision: edit("r1", 1) }))?.stampId).toBe("a-i-7");
  });

  it("reads a revision's changed lines from the agent's own tool call", () => {
    const diff = revisionDiff(edit("r-diff", 1, "C:\\work\\project\\src\\app.ts"));
    expect(diff.name).toBe("app.ts");
    expect(diff.folder).toBe("work/project/src");
    expect(diff.added).toBe(2);
    expect(diff.removed).toBe(1);
    expect(diff.lines.some((line) => line.kind === "add" && line.text === "const b = 3;")).toBe(true);
  });
});

describe("which thread each line works on", () => {
  it("ranks what asks for the person first, then live work, then the newest", () => {
    const ranked = rankOrders([
      order("done", { state: "delivered", updated_ms: 9 }), order("work", { state: "working" }), order("ask", { state: "question" }),
      order("none", { order: null, state: "idle" }),
    ]);
    expect(ranked.map((entry) => entry.session_id)).toEqual(["ask", "work", "done"]);
  });

  it("gives the first stop the order whose run crosses the most machines", () => {
    const rich = order("rich", { state: "delivered", revision: edit("r1", 1), check: { id: "c", command: "t", kind: "test", passed: true, summary: "", at_ms: 1, revision: 1 } });
    expect(tourOrder([order("live"), rich, order("ask", { state: "question" })])?.session_id).toBe("rich");
    expect(assignLines([], [order("live"), rich], 3)[0]).toBe("rich");
  });

  it("keeps a thread on its line whatever else changes", () => {
    const first = assignLines([], [order("a"), order("b")], 3);
    const later = assignLines(first, [order("c", { state: "question" }), order("b"), order("a")], 3);
    expect(later.indexOf("a")).toBe(first.indexOf("a"));
    expect(later.indexOf("b")).toBe(first.indexOf("b"));
    expect(later).toContain("c");
  });

  it("frees the line of a thread that is gone", () => {
    const first = assignLines([], [order("a"), order("b")], 2);
    expect(assignLines(first, [order("b")], 2).filter(Boolean)).toEqual(["b"]);
  });

  it("gives a full shaft's longest-finished line to live work, but never a pinned one", () => {
    const old = order("old", { state: "delivered", updated_ms: 1 });
    const newer = order("newer", { state: "delivered", updated_ms: 5 });
    const full = assignLines([], [old, newer], 2);
    const live = order("live", { state: "working", updated_ms: 9 });
    const replaced = assignLines(full, [old, newer, live], 2);
    expect(replaced).toContain("live");
    expect(replaced).not.toContain("old");
    const pinned = assignLines(full, [old, newer, live], 2, new Set([full.indexOf("old")]));
    expect(pinned).toContain("old");
    expect(pinned).not.toContain("newer");
  });

  it("does not move a finished order out for another finished one", () => {
    const full = assignLines([], [order("a", { state: "delivered" }), order("b", { state: "delivered" })], 2);
    expect(assignLines(full, [order("a", { state: "delivered" }), order("b", { state: "delivered" }), order("c", { state: "delivered", updated_ms: 99 })], 2)).toEqual(full);
  });
});

describe("readings that arrive late or twice", () => {
  it("drops a reading that is older than the one held", () => {
    const held = [order("a", { seq: 20, revisions: 2 })];
    const merged = mergeReadings(held, [order("a", { seq: 12, revisions: 1 })]);
    expect(merged).toBe(held);
  });

  it("keeps the same objects when nothing changed, so nothing repaints", () => {
    const held = [order("a"), order("b")];
    expect(mergeReadings(held, [order("a"), order("b")])).toBe(held);
  });

  it("takes a newer reading and a new turn even with a lower count", () => {
    const held = [order("a", { seq: 20 })];
    expect(mergeReadings(held, [order("a", { seq: 21, revisions: 3 })])[0].revisions).toBe(3);
    const next = order("a", { seq: 2, order: { turn_id: "a-t2", number: 2, text: "next", started_ms: 5000 } });
    expect(mergeReadings(held, [next])[0].order?.turn_id).toBe("a-t2");
  });

  it("forgets a thread that is no longer listed", () => {
    expect(mergeReadings([order("a"), order("b")], [order("b")]).map((entry) => entry.session_id)).toEqual(["b"]);
  });
});

describe("the replayable sample orders", () => {
  const at = (fixture: FixtureOrders, start: number, seconds: number, id: string) =>
    fixture.read(start + seconds * 1000).find((entry) => entry.session_id === id);

  it("runs a normal order from its request to its delivery", () => {
    const start = 1_000_000;
    const fixture = new FixtureOrders(start);
    const done = at(fixture, start, 0, "fixture-normal");
    expect(done?.state).toBe("delivered");
    expect(done?.revisions).toBe(2);
    expect(done?.files).toBe(2);
    expect(done?.check?.passed).toBe(true);
    expect(done?.check?.revision).toBe(2);
  });

  it("retries after a failed check and keeps both changes in its lineage", () => {
    const start = 2_000_000;
    const fixture = new FixtureOrders(start);
    const failed = at(fixture, start, 50, "fixture-retry");
    expect(failed?.check?.passed).toBe(false);
    expect(failed?.state).toBe("working");
    const retried = at(fixture, start, 82, "fixture-retry");
    expect(retried?.revisions).toBe(2);
    expect(retried?.check?.revision).toBe(1);
    const done = at(fixture, start, 200, "fixture-retry");
    expect(done?.state).toBe("delivered");
    expect(done?.check?.passed).toBe(true);
    expect(done?.lineage.map((entry) => entry.number)).toEqual([1, 2]);
    expect(done?.files).toBe(1);
  });

  it("holds an order at its question until the person answers that thread", () => {
    const start = 3_000_000;
    const fixture = new FixtureOrders(start);
    expect(at(fixture, start, 30, "fixture-question")?.state).toBe("question");
    expect(at(fixture, start, 600, "fixture-question")?.revisions).toBe(0);
    expect(fixture.answer("fixture-retry", start + 601_000)).toBe(false);
    expect(fixture.answer("fixture-question", start + 601_000)).toBe(true);
    const answered = at(fixture, start, 602, "fixture-question");
    expect(answered?.question).toBeNull();
    expect(answered?.state).toBe("working");
    expect(at(fixture, start, 640, "fixture-question")?.state).toBe("delivered");
  });

  it("repeats an older reading now and then, which the merge then ignores", () => {
    const start = 4_000_000;
    const fixture = new FixtureOrders(start);
    let held: FactoryOrder[] = [];
    let repeats = 0;
    let lastSeq = 0;
    let previous: FactoryOrder[] = [];
    for (let second = 0; second < 200; second += 4) {
      const reading = fixture.read(start + second * 1000);
      if (reading === previous) repeats += 1;
      previous = reading;
      held = mergeReadings(held, reading);
      const merged = held.find((entry) => entry.session_id === "fixture-retry");
      if (merged) {
        expect(merged.seq).toBeGreaterThanOrEqual(lastSeq);
        lastSeq = merged.seq;
      }
    }
    expect(repeats).toBeGreaterThan(0);
  });

  it("places a new order that runs by itself", () => {
    const start = 5_000_000;
    const fixture = new FixtureOrders(start);
    const id = fixture.dispatch("codex", "Codex", "openai-codex", "Write the changelog", start + 10_000);
    expect(at(fixture, start, 11, id)?.state).toBe("working");
    expect(at(fixture, start, 11, id)?.order?.text).toBe("Write the changelog");
    expect(at(fixture, start, 90, id)?.state).toBe("delivered");
  });
});
