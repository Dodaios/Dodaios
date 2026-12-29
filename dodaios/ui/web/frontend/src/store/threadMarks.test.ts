import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useEventStore } from "@/store/events";

/** A backend that knows the threads a, b and c. */
let marks: { pinned: Record<string, number>; archived: Record<string, number>; flags: Record<string, string>; order: Record<string, { session_ids: string[]; ordered_ms: number }> };
let known: Set<string>;
let calls: string[];
let answerWith: ((path: string, method: string) => Response | null) | null;

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

function backend(input: RequestInfo | URL, init?: RequestInit): Response {
  const path = String(input).replace("/api/agent-chat/", "");
  const method = init?.method ?? "GET";
  calls.push(`${method} ${path}`);
  const forced = answerWith?.(path, method);
  if (forced) return forced;
  const body = init?.body ? JSON.parse(String(init.body)) : {};
  if (path === "thread-marks/adopt") {
    for (const kind of ["pinned", "archived", "flags"] as const) {
      for (const [id, value] of Object.entries(body[kind] ?? {})) if (!known.has(id)) (marks[kind] as Record<string, unknown>)[id] = value;
    }
    for (const kind of ["pinned", "archived", "flags"]) for (const id of Object.keys(body[kind] ?? {})) known.add(id);
    marks.order = { ...body.order, ...marks.order };
  } else if (path === "thread-order") {
    marks.order = { ...marks.order, [body.project_id]: { session_ids: body.session_ids, ordered_ms: 50 } };
    if (body.session_ids.length === 0) delete marks.order[body.project_id];
  } else if (path.startsWith("sessions/")) {
    const id = path.split("/")[1];
    known.add(id);
    const set = (map: Record<string, unknown>, value: unknown) => { if (value) map[id] ??= value; else delete map[id]; };
    if (body.archived) delete marks.pinned[id];
    if ("pinned" in body) set(marks.pinned, body.pinned && 10);
    if ("archived" in body) set(marks.archived, body.archived && 20);
    if ("flag" in body) { delete marks.flags[id]; set(marks.flags, body.flag); }
  }
  return json(marks);
}

async function load() {
  vi.resetModules();
  const [threads, flags, sync] = await Promise.all([import("@/store/ideThreads"), import("@/store/threadFlags"), import("@/store/threadMarks")]);
  return { threads: threads.useIdeThreadsStore, flags: flags.useThreadFlagsStore, read: sync.readThreadMarks };
}
const store = (key: string, value: unknown) => localStorage.setItem(`jarvis.agenticIde.${key}`, JSON.stringify(value));

beforeEach(() => {
  localStorage.clear();
  marks = { pinned: {}, archived: {}, flags: {}, order: {} };
  known = new Set();
  calls = [];
  answerWith = null;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => backend(input, init)));
  useEventStore.setState({ toasts: [] });
});
afterEach(() => vi.unstubAllGlobals());

it("hands this profile's own marks over once and keeps showing them", async () => {
  store("threadPinned.v1", { a: 1 });
  store("threadArchived.v1", { b: 2 });
  store("threadFlags.v1", { a: "red" });
  store("threadOrder.v1", { shop: ["c", "a"] });
  store("threadOrderAt.v1", { shop: 7 });
  const { threads, flags, read } = await load();

  await read();
  await read();

  expect(calls).toEqual(["POST thread-marks/adopt", "GET thread-marks"]);
  expect(marks).toEqual({ pinned: { a: 1 }, archived: { b: 2 }, flags: { a: "red" }, order: { shop: { session_ids: ["c", "a"], ordered_ms: 7 } } });
  expect(threads.getState().pinned).toEqual({ a: 1 });
  expect(threads.getState().threadOrder).toEqual({ shop: ["c", "a"] });
  expect(flags.getState().flags).toEqual({ a: "red" });
});

it("loses no older mark when the first change comes before the handover", async () => {
  store("threadFlags.v1", { a: "red" });
  const { threads, flags } = await load();

  threads.getState().setPinned("a", true);

  await vi.waitFor(() => expect(calls.at(-1)).toBe("GET thread-marks"));
  expect(calls[0]).toBe("POST thread-marks/adopt");
  expect(Object.keys(marks.pinned)).toEqual(["a"]);
  expect(marks.flags).toEqual({ a: "red" });
  expect(flags.getState().flags).toEqual({ a: "red" });
});

it("stores a pin, an archive, a flag and an order, each shown at once", async () => {
  const { threads, flags, read } = await load();
  await read();

  threads.getState().setPinned("a", true);
  threads.getState().setPinned("b", true);
  threads.getState().archiveThread("a");
  flags.getState().toggleFlag("b", "blue");
  threads.getState().setThreadOrder("shop", ["b", "a"], 40);
  expect(Object.keys(threads.getState().pinned)).toEqual(["b"]);

  await vi.waitFor(() => expect(calls.at(-1)).toBe("GET thread-marks"));
  expect(marks).toEqual({ pinned: { b: 10 }, archived: { a: 20 }, flags: { b: "blue" }, order: { shop: { session_ids: ["b", "a"], ordered_ms: 50 } } });
  await vi.waitFor(() => expect(threads.getState().threadOrderAt).toEqual({ shop: 50 }));

  threads.getState().restoreThread("a");
  flags.getState().toggleFlag("b", "blue");
  threads.getState().setThreadOrder("shop", null);
  await vi.waitFor(() => expect(marks).toEqual({ pinned: { b: 10 }, archived: {}, flags: {}, order: {} }));
});

it("shows what an agent changed, and an archived chat leaves the screen", async () => {
  const { threads, flags, read } = await load();
  await read();
  threads.getState().openThread("a", "shop");

  marks = { pinned: { b: 3 }, archived: { a: 4 }, flags: { c: "orange" }, order: {} };
  await read();

  expect(threads.getState().pinned).toEqual({ b: 3 });
  expect(threads.getState().selection).toEqual({ projectId: "shop", sessionId: null });
  expect(flags.getState().flags).toEqual({ c: "orange" });
  // An archived chat the person opened on purpose afterwards stays open.
  threads.getState().openThread("a", "shop");
  marks = { ...marks, pinned: {} };
  await read();
  expect(threads.getState().selection.sessionId).toBe("a");
});

it("takes a refused change back and says why", async () => {
  const { threads, read } = await load();
  await read();
  answerWith = (path) => path.startsWith("sessions/") ? json({ detail: "database is locked" }, 500) : null;

  threads.getState().setPinned("a", true);

  await vi.waitFor(() => expect(threads.getState().pinned).toEqual({}));
});

it("keeps the marks in this profile on a backend that has no place for them", async () => {
  store("threadPinned.v1", { a: 1 });
  answerWith = () => json({ detail: "Not Found" }, 404);
  const { threads, read } = await load();

  await read();
  threads.getState().setPinned("b", true);
  await vi.waitFor(() => expect(calls.length).toBeGreaterThan(3));

  expect(Object.keys(threads.getState().pinned)).toEqual(["a", "b"]);
  // Nothing was handed over, so that is tried again after an update.
  expect(localStorage.getItem("jarvis.agenticIde.threadMarksAdopted.v1")).toBeNull();
});
