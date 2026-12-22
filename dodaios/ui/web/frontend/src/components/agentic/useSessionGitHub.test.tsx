import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  gitHubTargetId, peekGitHubReading, refreshPullRequest, resetSessionGitHubForTests, threadGitHubTarget, threadShowing, useGitHubReadings,
  useSessionGitHub, useSessionGitHubPane, useThreadGitHub, type SessionGitHubStatus,
} from "./useSessionGitHub";
import { resetConnectBudgetForTests } from "@/lib/connectBudget";
import { BATCH_ROUTE, resetThreadStatusBatchForTests } from "./threadStatusBatch";

const value: SessionGitHubStatus = {
  repo: "owner/repo", branch: "feature/a", url: "https://github.com/owner/repo/tree/feature/a",
  owned: true, published: true, available: true, reason: "", fetched_at: 1, state: "open", number: 1,
  ci_stale: false, ci: { state: "none", url: "", total: 0, passed: 0, failed: 0, pending: 0, running: 0, names: [], commit: "" },
};

beforeEach(() => {
  vi.useFakeTimers();
  // On a point of the thread rows' shared polling grid, so their next poll is one interval away.
  vi.setSystemTime(new Date("2026-01-01T00:00:00Z"));
  // GitHub's answer is as recent as the test's clock.
  value.fetched_at = Date.now() / 1000;
  resetConnectBudgetForTests();
  vi.spyOn(Math, "random").mockReturnValue(0.5);
  vi.spyOn(document, "hidden", "get").mockReturnValue(false);
});
afterEach(() => {
  cleanup();
  resetSessionGitHubForTests();
  resetThreadStatusBatchForTests();
  resetConnectBudgetForTests();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

it("shares one poll per workspace and refreshes PR/CI transitions", async () => {
  const fetcher = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ panes: { t1: value, t2: value } }) });
  vi.stubGlobal("fetch", fetcher);
  const a = renderHook(() => useSessionGitHub("w", "t1"));
  const b = renderHook(() => useSessionGitHub("w", "t2"));
  await act(() => vi.advanceTimersByTimeAsync(300));
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(a.result.current?.state).toBe("open");
  expect(b.result.current?.state).toBe("open");
  fetcher.mockResolvedValue({ ok: true, json: async () => ({ panes: { t1: { ...value, state: "merged" } } }) });
  await act(() => vi.advanceTimersByTimeAsync(20_000));
  expect(a.result.current?.state).toBe("merged");
  expect(b.result.current).toBeNull();
  a.unmount(); b.unmount();
  await act(() => vi.advanceTimersByTimeAsync(60_000));
  expect(fetcher).toHaveBeenCalledTimes(2);
});

it("hides obsolete identity on a branch/workspace change and marks failed refreshes", async () => {
  const fetcher = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ panes: { t1: value } }) });
  vi.stubGlobal("fetch", fetcher);
  const hook = renderHook(({ workspace }) => useSessionGitHub(workspace, "t1"), { initialProps: { workspace: "w" } });
  await act(() => vi.advanceTimersByTimeAsync(300));
  fetcher.mockRejectedValue(new Error("offline"));
  await act(() => vi.advanceTimersByTimeAsync(20_000));
  expect(hook.result.current?.available).toBe(false);
  hook.rerender({ workspace: "another" });
  expect(hook.result.current).toBeNull();
});

it("pauses while hidden and resumes through the shared budget", async () => {
  const fetcher = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ panes: {} }) });
  vi.stubGlobal("fetch", fetcher);
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
  renderHook(() => useSessionGitHub("w", "t1"));
  await act(() => vi.advanceTimersByTimeAsync(60_000));
  expect(fetcher).not.toHaveBeenCalled();
  hidden.mockReturnValue(false);
  act(() => document.dispatchEvent(new Event("visibilitychange")));
  expect(fetcher).not.toHaveBeenCalled();
  await act(() => vi.advanceTimersByTimeAsync(600));
  expect(fetcher).toHaveBeenCalledTimes(1);
});

it("aborts an in-flight poll when its last subscriber unmounts", async () => {
  const fetcher = vi.fn().mockImplementation(() => new Promise(() => {}));
  vi.stubGlobal("fetch", fetcher);
  const hook = renderHook(() => useSessionGitHub("w", "t1"));
  await act(() => vi.advanceTimersByTimeAsync(300));
  const signal = fetcher.mock.calls[0][1].signal as AbortSignal;
  hook.unmount();
  expect(signal.aborted).toBe(true);
});

const answer = (body: object) => ({ ok: true, json: async () => body });

/**
 * A backend whose thread rows answer through the batch route: `forThread`
 * gives each thread's answer for the n-th batch, `other` answers any other URL.
 */
function batchFetch(forThread: (id: string, batch: number) => object, other: (url: string) => object = () => ({ panes: {} })) {
  let batch = 0;
  return vi.fn(async (url: string, init?: RequestInit) => {
    if (url !== BATCH_ROUTE) return answer(other(url));
    batch += 1;
    const ids = (JSON.parse(String(init?.body)) as { session_ids: string[] }).session_ids;
    return answer({ threads: Object.fromEntries(ids.map((id) => [id, forThread(id, batch)])), done_gate: {}, errors: {} });
  });
}

it("spins before the first answer and while the backend reads it, then shows it", async () => {
  const fetcher = vi.fn()
    .mockResolvedValueOnce(answer({ panes: {}, refreshing: true, age: null, waiting: ["t1"] }))
    .mockResolvedValue(answer({ panes: { t1: value }, refreshing: false, age: 0, waiting: [] }));
  vi.stubGlobal("fetch", fetcher);
  const hook = renderHook(() => useSessionGitHubPane("w", "t1"));
  expect(hook.result.current).toEqual({ status: null, pending: true });
  await act(() => vi.advanceTimersByTimeAsync(200));
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(hook.result.current).toEqual({ status: null, pending: true });
  // A read on its way is asked about again within about a second.
  await act(() => vi.advanceTimersByTimeAsync(1_500));
  expect(fetcher).toHaveBeenCalledTimes(2);
  expect(hook.result.current).toEqual({ status: value, pending: false });
});

it("stops spinning for a pane the backend reads nothing for", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(answer({ panes: { t1: value }, refreshing: false, age: 0 })));
  const remote = renderHook(() => useSessionGitHubPane("w", "remote"));
  expect(remote.result.current.pending).toBe(true);
  await act(() => vi.advanceTimersByTimeAsync(200));
  expect(remote.result.current).toEqual({ status: null, pending: false });
});

it("shows a tab's last answer the moment it is visited again", async () => {
  const fetcher = vi.fn().mockResolvedValue(answer({ panes: { t1: value }, refreshing: false, age: 0 }));
  vi.stubGlobal("fetch", fetcher);
  const first = renderHook(() => useSessionGitHubPane("w", "t1"));
  await act(() => vi.advanceTimersByTimeAsync(200));
  first.unmount();
  await act(() => vi.advanceTimersByTimeAsync(5_000));
  fetcher.mockClear();
  const again = renderHook(() => useSessionGitHubPane("w", "t1"));
  // Painted from memory before any request: no spinner for a recent answer.
  expect(fetcher).not.toHaveBeenCalled();
  expect(again.result.current).toEqual({ status: value, pending: false });
});

it("keeps an old answer on screen and spins until the backend confirms it", async () => {
  const fetcher = vi.fn().mockResolvedValue(answer({ panes: { t1: value }, refreshing: false, age: 0 }));
  vi.stubGlobal("fetch", fetcher);
  const first = renderHook(() => useSessionGitHubPane("w", "t1"));
  await act(() => vi.advanceTimersByTimeAsync(200));
  first.unmount();
  await act(() => vi.advanceTimersByTimeAsync(120_000));
  const merged = { ...value, state: "merged" as const, fetched_at: Date.now() / 1000 };
  fetcher
    .mockResolvedValueOnce(answer({ panes: { t1: value }, refreshing: true, age: 125, waiting: [] }))
    .mockResolvedValue(answer({ panes: { t1: merged }, refreshing: false, age: 0, waiting: [] }));
  const again = renderHook(() => useSessionGitHubPane("w", "t1"));
  expect(again.result.current).toEqual({ status: value, pending: true });
  await act(() => vi.advanceTimersByTimeAsync(200));
  expect(again.result.current).toEqual({ status: value, pending: true });
  await act(() => vi.advanceTimersByTimeAsync(1_500));
  expect(again.result.current).toEqual({ status: merged, pending: false });
});

it("does not spin while a recent answer is merely being refreshed", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(answer({ panes: { t1: value }, refreshing: true, age: 20, waiting: [] })));
  const hook = renderHook(() => useSessionGitHubPane("w", "t1"));
  await act(() => vi.advanceTimersByTimeAsync(200));
  expect(hook.result.current).toEqual({ status: value, pending: false });
});

it("stops spinning when the status cannot be read", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
  const hook = renderHook(() => useSessionGitHubPane("w", "t1"));
  expect(hook.result.current.pending).toBe(true);
  await act(() => vi.advanceTimersByTimeAsync(200));
  expect(hook.result.current).toEqual({ status: null, pending: false });
});

it("follows a slow read up less often after a while, then returns to its rhythm", async () => {
  const fetcher = vi.fn().mockResolvedValue(answer({ panes: {}, refreshing: true, age: null, waiting: ["t1"] }));
  vi.stubGlobal("fetch", fetcher);
  renderHook(() => useSessionGitHubPane("w", "t1"));
  await act(() => vi.advanceTimersByTimeAsync(60_000));
  // Thirty quick follow-ups, then one every five seconds or so.
  expect(fetcher.mock.calls.length).toBeGreaterThan(30);
  expect(fetcher.mock.calls.length).toBeLessThan(45);
  fetcher.mockClear();
  fetcher.mockResolvedValue(answer({ panes: {}, refreshing: false, age: 0 }));
  await act(() => vi.advanceTimersByTimeAsync(10_000));
  const settled = fetcher.mock.calls.length;
  await act(() => vi.advanceTimersByTimeAsync(9_000));
  expect(fetcher.mock.calls.length).toBe(settled);
});

it("stops spinning and says unavailable when the backend's reads keep failing", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(answer({
    panes: { t1: value }, refreshing: false, age: 600, waiting: [], failed: true,
  })));
  const hook = renderHook(() => useSessionGitHubPane("w", "t1"));
  await act(() => vi.advanceTimersByTimeAsync(200));
  expect(hook.result.current.pending).toBe(false);
  expect(hook.result.current.status?.available).toBe(false);
});

it("asks at once when a pane joins a workspace that is already being polled", async () => {
  const fetcher = vi.fn().mockResolvedValue(answer({ panes: { t1: value }, refreshing: false, age: 0 }));
  vi.stubGlobal("fetch", fetcher);
  renderHook(() => useSessionGitHubPane("w", "t1"));
  await act(() => vi.advanceTimersByTimeAsync(200));
  expect(fetcher).toHaveBeenCalledTimes(1);
  // A new pane may reuse a closed pane's name: the backend is asked well
  // before the next regular poll.
  renderHook(() => useSessionGitHubPane("w", "t2"));
  await act(() => vi.advanceTimersByTimeAsync(200));
  expect(fetcher).toHaveBeenCalledTimes(2);
});

it("spins when GitHub's own answer is old, even on a board read moments ago", async () => {
  const stale = { ...value, fetched_at: Date.now() / 1000 - 300 };
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(answer({ panes: { t1: stale }, refreshing: true, age: 1, waiting: [] })));
  const hook = renderHook(() => useSessionGitHubPane("w", "t1"));
  await act(() => vi.advanceTimersByTimeAsync(200));
  expect(hook.result.current).toEqual({ status: stale, pending: true });
});

it("asks the backend to hold a follow-up until its read lands", async () => {
  const fetcher = vi.fn()
    .mockResolvedValueOnce(answer({ panes: {}, refreshing: true, age: null, waiting: ["t1"] }))
    .mockResolvedValue(answer({ panes: { t1: value }, refreshing: false, age: 0, waiting: [] }));
  vi.stubGlobal("fetch", fetcher);
  renderHook(() => useSessionGitHubPane("w", "t1"));
  await act(() => vi.advanceTimersByTimeAsync(400));
  expect(fetcher).toHaveBeenCalledTimes(2);
  expect(String(fetcher.mock.calls[0][0])).not.toContain("wait=");
  expect(String(fetcher.mock.calls[0][0])).toContain("instant=1");
  expect(String(fetcher.mock.calls[1][0])).toContain("wait=4");
});

it("reads many threads and panes at once, and a target that joins does not restart the others", async () => {
  const fetcher = batchFetch(
    (id) => ({ panes: { thread: { ...value, number: id === "a" ? 1 : 2 } } }),
    () => ({ panes: { t1: { ...value, number: 9 } } }),
  );
  vi.stubGlobal("fetch", fetcher);
  const a = threadGitHubTarget("a");
  const b = threadGitHubTarget("b");
  const pane = { key: "w", pane: "t1" };
  const hook = renderHook(({ targets }) => useGitHubReadings(targets), { initialProps: { targets: [a, pane] } });
  expect(hook.result.current.get(gitHubTargetId(a))).toMatchObject({ status: null, answered: false, readAt: null });
  await act(() => vi.advanceTimersByTimeAsync(300));
  expect(fetcher).toHaveBeenCalledTimes(2);
  expect(hook.result.current.get(gitHubTargetId(a))).toMatchObject({ answered: true, status: { number: 1 } });
  expect(hook.result.current.get(gitHubTargetId(pane))?.status?.number).toBe(9);

  hook.rerender({ targets: [a, pane, b] });
  await act(() => vi.advanceTimersByTimeAsync(300));
  // Only the new thread was asked about.
  expect(fetcher).toHaveBeenCalledTimes(3);
  expect(hook.result.current.get(gitHubTargetId(b))?.status?.number).toBe(2);
});

it("shows a quiet target from what was read last and does not ask about it again", async () => {
  const fetcher = batchFetch(() => ({ panes: { thread: { ...value, state: "merged" } } }));
  vi.stubGlobal("fetch", fetcher);
  const hook = renderHook(({ quiet }) => useGitHubReadings([threadGitHubTarget("a", quiet)]), { initialProps: { quiet: false } });
  await act(() => vi.advanceTimersByTimeAsync(300));
  expect(fetcher).toHaveBeenCalledTimes(1);
  hook.rerender({ quiet: true });
  await act(() => vi.advanceTimersByTimeAsync(120_000));
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(hook.result.current.get(gitHubTargetId(threadGitHubTarget("a")))?.status?.state).toBe("merged");
  expect(peekGitHubReading(threadGitHubTarget("a")).answered).toBe(true);
  hook.unmount();
});

it("keeps a thread's previously visible PR when the backend answers empty while refreshing", async () => {
  const merged: SessionGitHubStatus = { ...value, state: "merged", number: 2159 };
  const fetcher = batchFetch((_id, batch) => (batch === 2
    // Simulate backend restart or cache eviction: empty panes while a new read starts.
    ? { panes: {}, refreshing: true, age: null, waiting: ["thread"] }
    : { panes: { thread: merged }, refreshing: false, age: 0, waiting: [] }));
  vi.stubGlobal("fetch", fetcher);
  const hook = renderHook(() => useSessionGitHubPane("thread:s-old", "thread"));
  await act(() => vi.advanceTimersByTimeAsync(200));
  expect(hook.result.current.status?.number).toBe(2159);

  // Next poll returns empty panes + refreshing: true; the PR icon must NOT disappear!
  await act(() => vi.advanceTimersByTimeAsync(20_000));
  expect(hook.result.current.status?.number).toBe(2159);
  expect(hook.result.current.status?.state).toBe("merged");
});

it("stops polling an idle thread once its merged PR is known, and resumes when it updates", async () => {
  const merged: SessionGitHubStatus = { ...value, state: "merged", number: 2152 };
  const fetcher = batchFetch(() => ({ panes: { thread: merged }, refreshing: false, age: 0, waiting: [] }));
  vi.stubGlobal("fetch", fetcher);
  const initialUpdated = Date.now() - 60_000;
  const hook = renderHook(
    ({ running, updatedMs }) => useThreadGitHub("s-settled", { running, waiting: false, updatedMs }),
    { initialProps: { running: false, updatedMs: initialUpdated } },
  );
  await act(() => vi.advanceTimersByTimeAsync(300));
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(hook.result.current.status?.number).toBe(2152);

  // Advance 2 minutes: a settled idle thread keeps its merged PR icon without re-polling.
  await act(() => vi.advanceTimersByTimeAsync(120_000));
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(hook.result.current.status?.number).toBe(2152);

  // Once the thread receives a new message, polling resumes immediately.
  hook.rerender({ running: false, updatedMs: Date.now() + 1_000 });
  await act(() => vi.advanceTimersByTimeAsync(300));
  expect(fetcher).toHaveBeenCalledTimes(2);
});

it("asks again at once about a pull request changed here, and only where it is shown", async () => {
  let state = "draft";
  const other: SessionGitHubStatus = { ...value, number: 8 };
  const fetcher = batchFetch((id) => ({
    panes: { thread: id === "s-7" ? { ...value, number: 7, state } : other }, refreshing: false, age: 0, waiting: [],
  }));
  vi.stubGlobal("fetch", fetcher);
  const seven = renderHook(() => useSessionGitHubPane("thread:s-7", "thread"));
  renderHook(() => useSessionGitHubPane("thread:s-8", "thread"));
  await act(() => vi.advanceTimersByTimeAsync(200));
  expect(fetcher).toHaveBeenCalledTimes(1);

  state = "closed";
  refreshPullRequest("Owner/Repo", 7);
  await act(() => vi.advanceTimersByTimeAsync(200));

  expect(fetcher).toHaveBeenCalledTimes(2);
  expect(JSON.parse(String(fetcher.mock.calls[1][1]?.body)).session_ids).toEqual(["s-7"]);
  expect(seven.result.current.status?.state).toBe("closed");
});

it("wakes a finished thread whose pull request is reopened here", async () => {
  let state = "closed";
  const fetcher = batchFetch(() => ({
    panes: { thread: { ...value, number: 7, state } }, refreshing: false, age: 0, waiting: [],
  }));
  vi.stubGlobal("fetch", fetcher);
  const hook = renderHook(() => useThreadGitHub("s-done", { running: false, waiting: false, updatedMs: Date.now() - 60_000 }));
  await act(() => vi.advanceTimersByTimeAsync(300));
  await act(() => vi.advanceTimersByTimeAsync(120_000));
  expect(fetcher).toHaveBeenCalledTimes(1);

  state = "open";
  act(() => refreshPullRequest("owner/repo", 7));
  await act(() => vi.advanceTimersByTimeAsync(300));

  expect(fetcher).toHaveBeenCalledTimes(2);
  expect(hook.result.current.status?.state).toBe("open");
});

it("knows which thread opened a pull request from the badges it has read", async () => {
  vi.stubGlobal("fetch", batchFetch((id) => ({
    panes: { thread: { ...value, number: id === "s-7" ? 7 : 8 } }, refreshing: false, age: 0, waiting: [],
  })));
  renderHook(() => useSessionGitHubPane("thread:s-7", "thread"));
  renderHook(() => useSessionGitHubPane("thread:s-8", "thread"));
  await act(() => vi.advanceTimersByTimeAsync(200));

  expect(threadShowing("Owner/Repo", 7)).toBe("s-7");
  expect(threadShowing("owner/repo", 9)).toBe("");
});
