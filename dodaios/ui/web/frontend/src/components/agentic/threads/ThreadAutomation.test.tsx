import { intervalMinutes, intervalParts } from "./LoopInterval";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { folderViewId } from "@/store/panelWorkspace";
import { scmApi } from "../sidePanel/git/scm/scmApi";
import { ThreadCommits, ThreadLoop } from "./ThreadAutomation";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it("reads the current checkout on demand and opens the selected commit", async () => {
  const id = "abcd1234";
  const commit = { id, parents: [], author: "A", email: "", date: 1, refs: [], subject: "Fix tests" };
  const count = vi.spyOn(scmApi, "commitCount").mockResolvedValue({ count: 4321 });
  const graph = vi.spyOn(scmApi, "graph").mockResolvedValue({
    commits: [commit], more: false, head: id, incoming: [], outgoing: [], upstream: "",
  });
  const details = vi.spyOn(scmApi, "commit").mockResolvedValue({
    ...commit, committer: "A", committer_date: 1, message: "Fix tests", stat: "",
    files: [{ path: "test.py", original: "", letter: "M" }],
  });
  render(<ThreadCommits folder="/checkout" visible row="" revision={1} />);
  expect(await screen.findByText("4,321")).toBeTruthy();
  expect(count).toHaveBeenCalledWith(folderViewId("/checkout"), expect.any(AbortSignal));
  expect(graph).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByTestId("overview-commits"));
  fireEvent.click(await screen.findByText("Fix tests"));
  expect(graph).toHaveBeenCalledWith(folderViewId("/checkout"), "current", 0, 5, expect.anything());
  expect(await screen.findByText("test.py")).toBeTruthy();
  expect(details).toHaveBeenCalledWith(folderViewId("/checkout"), id);
});

it("refreshes the collapsed count and distinguishes an empty history from a missing one", async () => {
  const count = vi.spyOn(scmApi, "commitCount").mockResolvedValueOnce({ count: 0 })
    .mockResolvedValueOnce({ count: 12 }).mockRejectedValue(new Error("not a repository"));
  const view = (revision: number, visible = true) => <ThreadCommits folder="/checkout" visible={visible} row="" revision={revision} />;
  const { rerender } = render(view(1, false));
  expect(count).not.toHaveBeenCalled();
  rerender(view(1));
  expect(await screen.findByText("0")).toBeTruthy();
  rerender(view(2));
  expect(await screen.findByText("12")).toBeTruthy();
  fireEvent.focus(window);
  await waitFor(() => expect(screen.queryByText("12")).toBeNull());
  expect(screen.queryByText("0")).toBeNull();
});

it("counts a running older server's paged history and reuses the last offset", async () => {
  let total = 7354;
  const offsets: number[] = [];
  vi.stubGlobal("fetch", async (input: string) => {
    const url = new URL(input, "http://localhost");
    if (url.pathname.endsWith("/commit-count")) return Response.json({ detail: "Not Found" }, { status: 404 });
    expect(url.searchParams.get("scope")).toBe("current");
    const start = Number(url.searchParams.get("skip"));
    const end = start + Number(url.searchParams.get("limit"));
    offsets.push(start);
    const length = Math.max(0, Math.min(end, total) - start);
    return Response.json({ head: "abc", commits: Array(length).fill({}), more: end < total });
  });
  const workspace = folderViewId("/legacy");
  expect(await scmApi.commitCount(workspace)).toEqual({ count: total });
  expect(offsets.length).toBeLessThan(14);
  offsets.length = 0;
  total++;
  expect(await scmApi.commitCount(workspace)).toEqual({ count: total });
  expect(offsets).toEqual([7353]);
  total = 0;
  expect(await scmApi.commitCount(workspace)).toEqual({ count: 0 });
});

it("saves combined intervals as minutes and keeps drafts local to their thread", async () => {
  const requests: unknown[] = [];
  const fetcher = vi.fn(async (_url: string, init?: RequestInit) => {
    if (init?.body) requests.push(JSON.parse(String(init.body)));
    return { ok: true, json: async () => ({ loop: null }) };
  });
  vi.stubGlobal("fetch", fetcher);
  const view = render(<ThreadLoop sessionId="a" visible row="" />);
  fireEvent.click(await screen.findByTestId("overview-loop"));
  fireEvent.change(await screen.findByRole("textbox"), { target: { value: "Review" } });
  expect(screen.queryByRole("combobox")).toBeNull();
  fireEvent.click(screen.getByTestId("loop-preset-15"));
  expect(screen.getByTestId("loop-preset-15").getAttribute("aria-pressed")).toBe("true");
  fireEvent.change(screen.getByRole("spinbutton", { name: "Minutes" }), { target: { value: "0" } });
  expect(screen.getByText("Start loop").hasAttribute("disabled")).toBe(true);
  fireEvent.change(screen.getByRole("spinbutton", { name: "Hours" }), { target: { value: "1" } });
  fireEvent.change(screen.getByRole("spinbutton", { name: "Minutes" }), { target: { value: "30" } });
  fireEvent.click(screen.getByText("Start loop"));
  await waitFor(() => expect(requests).toEqual([{ operation: "save", minutes: 90, prompt: "Review" }]));
  view.rerender(<ThreadLoop key="b" sessionId="b" visible row="" />);
  fireEvent.click(await screen.findByTestId("overview-loop"));
  expect((await screen.findByRole("textbox") as HTMLTextAreaElement).value).toBe("");
});

it("round-trips saved intervals and rejects values outside the scheduler range", () => {
  for (const n of [1, 90, 1505, 527040]) expect(intervalMinutes(intervalParts(n))).toBe(n);
  for (const n of ["-1", "1.5", "527041", "1e2", ""]) {
    expect(intervalMinutes({ 1440: "0", 60: "0", 1: n })).toBe(0);
  }
});
