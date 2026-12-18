import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useThreadFlagsStore } from "@/store/threadFlags";
import {
  concludeFront,
  fetchResumeAllPreview,
  fetchSummaryAgents,
  fetchWorkNotice,
  fetchWorkQuick,
  fetchWorkResumeSettings,
  fetchWorkSummary,
  fetchWorkTile,
  putWorkResumeSettings,
  reopenFront,
  resumeAllFronts,
  resumeFront,
} from "./workResumeApi";

type Call = [string, RequestInit | undefined];

function stubFetch(response: () => Response = () => Response.json({ ok: true })) {
  const fetcher = vi.fn(async (_url: string, _init?: RequestInit) => response());
  vi.stubGlobal("fetch", fetcher);
  return fetcher;
}

const calledUrl = (fetcher: ReturnType<typeof stubFetch>, index = 0) =>
  new URL((fetcher.mock.calls[index] as Call)[0], "http://local");
const calledInit = (fetcher: ReturnType<typeof stubFetch>, index = 0) =>
  (fetcher.mock.calls[index] as Call)[1];
const sentBody = (fetcher: ReturnType<typeof stubFetch>, index = 0) =>
  JSON.parse(String(calledInit(fetcher, index)?.body));

beforeEach(() => useThreadFlagsStore.setState({ flags: {} }));
afterEach(() => vi.unstubAllGlobals());

it("sends only red-flagged threads as focus, in flag order", async () => {
  useThreadFlagsStore.setState({ flags: { a: "red", b: "orange", c: "red", d: "blue" } });
  const fetcher = stubFetch(() => Response.json({ count: 2, needs_you: true }));
  await expect(fetchWorkTile()).resolves.toEqual({ count: 2, needs_you: true });
  const url = calledUrl(fetcher);
  expect(url.pathname).toBe("/api/work-resume/tile");
  expect(url.searchParams.getAll("focus")).toEqual(["a", "c"]);
  expect(calledInit(fetcher)).toEqual({ cache: "no-store" });
});

it("caps the focus list at 50 threads", async () => {
  const flags = Object.fromEntries(Array.from({ length: 60 }, (_, i) => [`s${i}`, "red" as const]));
  useThreadFlagsStore.setState({ flags });
  const fetcher = stubFetch(() => Response.json({ show: false, counts: {} }));
  await fetchWorkNotice();
  const focus = calledUrl(fetcher).searchParams.getAll("focus");
  expect(focus).toHaveLength(50);
  expect(focus[0]).toBe("s0");
  expect(focus[49]).toBe("s49");
});

it("asks for a refresh only when told to", async () => {
  const fetcher = stubFetch(() => Response.json({ all: [] }));
  await fetchWorkSummary();
  await fetchWorkSummary(true);
  expect(calledUrl(fetcher, 0).pathname).toBe("/api/work-resume/summary");
  expect(calledUrl(fetcher, 0).searchParams.has("refresh")).toBe(false);
  expect(calledUrl(fetcher, 1).searchParams.get("refresh")).toBe("true");
  expect(calledInit(fetcher, 1)).toEqual({ cache: "no-store" });
});

it("keeps focus next to the quick tab", async () => {
  useThreadFlagsStore.setState({ flags: { one: "red" } });
  const fetcher = stubFetch(() => Response.json({ tab: "finished", fronts: [], unreadable: [] }));
  await fetchWorkQuick("finished");
  const url = calledUrl(fetcher);
  expect(url.pathname).toBe("/api/work-resume/quick");
  expect(url.searchParams.get("tab")).toBe("finished");
  expect(url.searchParams.getAll("focus")).toEqual(["one"]);
});

it("reads the resume-all preview with focus and no cache", async () => {
  useThreadFlagsStore.setState({ flags: { x: "red" } });
  const fetcher = stubFetch(() => Response.json({ count: 1, fronts: [] }));
  await fetchResumeAllPreview();
  expect(calledUrl(fetcher).pathname).toBe("/api/work-resume/resume-all");
  expect(calledUrl(fetcher).searchParams.getAll("focus")).toEqual(["x"]);
  expect(calledInit(fetcher)).toEqual({ cache: "no-store" });
});

it("posts conclude and reopen with the front key alone", async () => {
  const fetcher = stubFetch();
  await concludeFront("front-1");
  await reopenFront("front-2");
  expect(fetcher.mock.calls[0][0]).toBe("/api/work-resume/fronts/conclude");
  expect(fetcher.mock.calls[1][0]).toBe("/api/work-resume/fronts/reopen");
  for (const index of [0, 1]) {
    const init = calledInit(fetcher, index);
    expect(init?.method).toBe("POST");
    expect(init?.headers).toEqual({ "Content-Type": "application/json" });
  }
  expect(sentBody(fetcher, 0)).toEqual({ key: "front-1" });
  expect(sentBody(fetcher, 1)).toEqual({ key: "front-2" });
});

it("sends the focus list in the body when resuming", async () => {
  useThreadFlagsStore.setState({ flags: { r1: "red", o1: "orange", r2: "red" } });
  const fetcher = stubFetch(() => Response.json({ ok: true, resumed: 2 }));
  await resumeFront("front-3");
  await expect(resumeAllFronts()).resolves.toEqual({ ok: true, resumed: 2 });
  expect(fetcher.mock.calls[0][0]).toBe("/api/work-resume/fronts/resume");
  expect(sentBody(fetcher, 0)).toEqual({ key: "front-3", focus: ["r1", "r2"] });
  expect(fetcher.mock.calls[1][0]).toBe("/api/work-resume/resume-all");
  expect(sentBody(fetcher, 1)).toEqual({ confirm: true, focus: ["r1", "r2"] });
});

it("sends an empty focus list when nothing is flagged red", async () => {
  const fetcher = stubFetch();
  await resumeFront("k");
  expect(sentBody(fetcher)).toEqual({ key: "k", focus: [] });
});

it("reads settings and summary agents without focus", async () => {
  useThreadFlagsStore.setState({ flags: { a: "red" } });
  const fetcher = stubFetch(() => Response.json({ agents: [] }));
  await fetchWorkResumeSettings();
  await expect(fetchSummaryAgents()).resolves.toEqual({ agents: [] });
  expect(fetcher.mock.calls[0][0]).toBe("/api/work-resume/settings");
  expect(fetcher.mock.calls[1][0]).toBe("/api/work-resume/ai-agents");
  expect(calledInit(fetcher, 0)).toEqual({ cache: "no-store" });
});

it("puts settings with an empty agent by default", async () => {
  const fetcher = stubFetch();
  await putWorkResumeSettings(true);
  await putWorkResumeSettings(false, "agent-1");
  const init = calledInit(fetcher);
  expect(fetcher.mock.calls[0][0]).toBe("/api/work-resume/settings");
  expect(init?.method).toBe("PUT");
  expect(init?.headers).toEqual({ "Content-Type": "application/json" });
  expect(sentBody(fetcher, 0)).toEqual({ ai_front_lines: true, ai_agent: "" });
  expect(sentBody(fetcher, 1)).toEqual({ ai_front_lines: false, ai_agent: "agent-1" });
});

it("surfaces the server's string detail on failure", async () => {
  stubFetch(() => Response.json({ detail: "front-not-found" }, { status: 404 }));
  await expect(concludeFront("gone")).rejects.toThrow("front-not-found");
});

it("falls back to a generic code when the detail is not a string", async () => {
  stubFetch(() => Response.json({ detail: { code: "x" } }, { status: 422 }));
  await expect(resumeFront("k")).rejects.toThrow(/^resume-failed$/);
});

it("falls back to a generic code when the error body is not JSON", async () => {
  stubFetch(() => new Response("<html>oops</html>", { status: 500 }));
  const error = await fetchWorkSummary().catch((exc: unknown) => exc);
  expect(error).toBeInstanceOf(Error);
  expect((error as Error).message).toBe("summary-failed");
});

it("names the call that failed in each generic code", async () => {
  stubFetch(() => new Response("", { status: 503 }));
  const cases: [() => Promise<unknown>, string][] = [
    [() => fetchWorkTile(), "tile-failed"],
    [() => fetchWorkQuick("all"), "quick-failed"],
    [() => fetchWorkNotice(), "notice-failed"],
    [() => reopenFront("k"), "reopen-failed"],
    [() => fetchResumeAllPreview(), "resume-all-failed"],
    [() => resumeAllFronts(), "resume-all-failed"],
    [() => fetchWorkResumeSettings(), "settings-failed"],
    [() => putWorkResumeSettings(true), "settings-failed"],
    [() => fetchSummaryAgents(), "ai-agents-failed"],
  ];
  for (const [call, code] of cases) {
    await expect(call()).rejects.toThrow(new RegExp(`^${code}$`));
  }
});
