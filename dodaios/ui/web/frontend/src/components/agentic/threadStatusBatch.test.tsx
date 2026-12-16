import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { resetConnectBudgetForTests } from "@/lib/connectBudget";
import {
  BATCH_ROUTE, alignedDelay, askThreadDoneGate, askThreadStatus, resetThreadStatusBatchForTests,
} from "./threadStatusBatch";
import { resetPaneDoneGateForTests, usePaneDoneGate } from "./usePaneDoneGate";
import { resetSessionGitHubForTests, THREAD_ENTRY, useThreadGitHub } from "./useSessionGitHub";

type Body = { session_ids: string[]; done_gate_ids: string[]; wait?: number };

const respond = (body: unknown, status = 200) => ({ ok: status < 400, status, json: async () => body });

/** A backend with the batch route; records every request body it was sent. */
function backend() {
  const bodies: Body[] = [];
  const fetcher = vi.fn(async (url: string, init?: RequestInit) => {
    if (url !== BATCH_ROUTE) return respond({ panes: {} });
    const body = JSON.parse(String(init?.body)) as Body;
    bodies.push(body);
    return respond({
      threads: Object.fromEntries(body.session_ids.filter((id) => id !== "gone").map((id) => [
        id, { panes: { thread: { number: Number(id.replace(/\D/g, "")) || 0 } }, refreshing: false, age: 0 },
      ])),
      done_gate: Object.fromEntries(body.done_gate_ids.map((id) => [id, { panes: { thread: null } }])),
      errors: { threads: { gone: { status: 404, detail: "Thread not found." } }, done_gate: {} },
    });
  });
  return { fetcher, bodies };
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-01-01T00:00:00Z"));
  resetConnectBudgetForTests();
  vi.spyOn(document, "hidden", "get").mockReturnValue(false);
});
afterEach(() => {
  cleanup();
  resetThreadStatusBatchForTests();
  resetSessionGitHubForTests();
  resetPaneDoneGateForTests();
  resetConnectBudgetForTests();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

it("sends the questions asked together as one request, each thread once", async () => {
  const { fetcher, bodies } = backend();
  vi.stubGlobal("fetch", fetcher);
  const answers = Promise.all([
    askThreadStatus("t1"), askThreadStatus("t2"), askThreadStatus("t1"), askThreadDoneGate("t2"),
  ]);
  await act(() => vi.advanceTimersByTimeAsync(100));
  const [one, two, again, gate] = await answers;
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(bodies).toEqual([{ session_ids: ["t1", "t2"], done_gate_ids: ["t2"] }]);
  expect(one.panes.thread).toEqual({ number: 1 });
  expect(two.panes.thread).toEqual({ number: 2 });
  expect(again).toBe(one);
  expect(gate).toEqual({ panes: { thread: null } });
});

it("fails only the thread the backend could not answer", async () => {
  vi.stubGlobal("fetch", backend().fetcher);
  const known = askThreadStatus("t3");
  const gone = askThreadStatus("gone");
  const settled = Promise.allSettled([known, gone]);
  await act(() => vi.advanceTimersByTimeAsync(100));
  const [first, second] = await settled;
  expect(first.status).toBe("fulfilled");
  expect(second.status).toBe("rejected");
});

it("keeps a follow-up that waits for a read out of the quick request", async () => {
  const { fetcher, bodies } = backend();
  vi.stubGlobal("fetch", fetcher);
  const answers = Promise.all([askThreadStatus("t1"), askThreadStatus("t2", 4)]);
  await act(() => vi.advanceTimersByTimeAsync(100));
  await answers;
  expect(bodies).toEqual([
    { session_ids: ["t1"], done_gate_ids: [] },
    { session_ids: ["t2"], done_gate_ids: [], wait: 4 },
  ]);
});

it("asks a backend without the batch route on the single routes", async () => {
  const fetcher = vi.fn(async (url: string) => (url === BATCH_ROUTE
    ? respond({ detail: "Not Found" }, 404)
    : respond({ panes: { thread: { from: url } } })));
  vi.stubGlobal("fetch", fetcher);
  const answers = Promise.all([askThreadStatus("t1", 4), askThreadDoneGate("t1")]);
  await act(() => vi.advanceTimersByTimeAsync(100));
  const [status, gate] = await answers;
  expect(status.panes.thread).toEqual({ from: "/api/agentic-ide/git/thread-status?session_id=t1&instant=1&wait=4" });
  expect(gate).toEqual({ panes: { thread: { from: "/api/agentic-ide/git/thread-done-gate?session_id=t1" } } });
  // It is not asked for the batch again.
  const later = askThreadStatus("t2");
  await act(() => vi.advanceTimersByTimeAsync(100));
  await later;
  expect(fetcher.mock.calls.filter(([url]) => url === BATCH_ROUTE)).toHaveLength(1);
});

it("drops a question whose row stopped listening before the request left", async () => {
  const { fetcher, bodies } = backend();
  vi.stubGlobal("fetch", fetcher);
  const controller = new AbortController();
  const dropped = askThreadStatus("t1", 0, controller.signal);
  const kept = askThreadStatus("t2");
  controller.abort();
  await expect(dropped).rejects.toThrow();
  await act(() => vi.advanceTimersByTimeAsync(100));
  await kept;
  expect(bodies).toEqual([{ session_ids: ["t2"], done_gate_ids: [] }]);
});

it("lands every row on the same grid point, at least half an interval away", () => {
  expect(alignedDelay(20_000, 40_000)).toBe(20_000);
  expect(alignedDelay(20_000, 40_300)).toBe(19_700);
  expect(alignedDelay(20_000, 51_000)).toBe(29_000);
  expect(alignedDelay(100, 1_020)).toBe(80);
});

it("polls twenty thread rows with one request per interval instead of one per row", async () => {
  const { fetcher, bodies } = backend();
  vi.stubGlobal("fetch", fetcher);
  const ids = Array.from({ length: 20 }, (_, index) => `t${index + 1}`);
  const rows = renderHook(() => ids.map((id) => ({
    github: useThreadGitHub(id),
    gate: usePaneDoneGate(`thread:${id}`, THREAD_ENTRY),
  })));
  await act(() => vi.advanceTimersByTimeAsync(500));
  expect(fetcher.mock.calls.every(([url]) => url === BATCH_ROUTE)).toBe(true);
  expect(fetcher.mock.calls.length).toBeLessThanOrEqual(2);
  expect(new Set(bodies.flatMap((body) => body.session_ids))).toEqual(new Set(ids));
  expect(new Set(bodies.flatMap((body) => body.done_gate_ids))).toEqual(new Set(ids));
  expect(rows.result.current[6].github.status).toMatchObject({ number: 7 });

  // A minute on: three GitHub polls and four done-gate polls, shared by all
  // twenty rows, and the two meet in one request when their grids coincide.
  const before = fetcher.mock.calls.length;
  await act(() => vi.advanceTimersByTimeAsync(60_000));
  const polls = bodies.slice(before);
  expect(polls.length).toBeLessThanOrEqual(6);
  expect(polls.every((body) => [0, 20].includes(body.session_ids.length))).toBe(true);
  expect(polls.every((body) => [0, 20].includes(body.done_gate_ids.length))).toBe(true);
  expect(polls.filter((body) => body.session_ids.length === 20)).toHaveLength(3);
  expect(polls.filter((body) => body.done_gate_ids.length === 20)).toHaveLength(4);
});
