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

it("reads only the active thread and opens the selected commit", async () => {
  const id = "abcd1234";
  const commit = { id, parents: [], author: "A", email: "", date: 1, refs: [], subject: "Fix tests" };
  const read = vi.spyOn(scmApi, "threadCommits").mockResolvedValue([commit]);
  const graph = vi.spyOn(scmApi, "graph");
  const count = vi.spyOn(scmApi, "commitCount");
  const patch = vi.spyOn(scmApi, "commitFile").mockResolvedValue({
    path: "test.py", original_path: "test.py", before: "old line\n", after: "new line\n", binary: false,
  });
  const details = vi.spyOn(scmApi, "commit").mockResolvedValue({
    ...commit, committer: "A", committer_date: 1, message: "Fix tests", stat: "",
    files: [{ path: "test.py", original: "", letter: "M" }],
  });
  render(<ThreadCommits sessionId="alpha" folder="/checkout" visible row="" revision={1} />);
  expect(await screen.findByText("1")).toBeTruthy();
  expect(read).toHaveBeenCalledWith("alpha", expect.any(AbortSignal));
  expect(graph).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByTestId("overview-commits"));
  fireEvent.click(await screen.findByText("Fix tests"));
  expect(graph).not.toHaveBeenCalled();
  expect(count).not.toHaveBeenCalled();
  expect(await screen.findByText("old line")).toBeTruthy();
  expect(screen.getByText("new line")).toBeTruthy();
  expect(patch).toHaveBeenCalledWith(folderViewId("/checkout"), id, "test.py", "");
  fireEvent.change(screen.getByPlaceholderText("Filter changed files"), { target: { value: "absent" } });
  expect(screen.getByText("No matching files")).toBeTruthy();
  expect(screen.queryByText("old line")).toBeNull();
  expect(details).toHaveBeenCalledWith(folderViewId("/checkout"), id);
});

it("shows additions and deletions through nested folders and preserves color on selection", async () => {
  const commit = { id: "abcdef12", parents: [], author: "A", email: "", date: 1, refs: [], subject: "Move files" };
  vi.spyOn(scmApi, "threadCommits").mockResolvedValue([commit]);
  vi.spyOn(scmApi, "commit").mockResolvedValue({
    ...commit, committer: "A", committer_date: 1, message: commit.subject, stat: "",
    files: [
      { path: "src/old/obsolete.py", original: "", letter: "D" },
      { path: "src/new/start.py", original: "", letter: "A" },
      { path: "src/new/edit.py", original: "", letter: "M" },
    ],
  });
  vi.spyOn(scmApi, "commitFile").mockResolvedValue({
    path: "", original_path: "", before: "", after: "", binary: true,
  });
  render(<ThreadCommits sessionId="alpha" folder="/checkout" visible row="" revision={1} />);
  fireEvent.click(await screen.findByTestId("overview-commits"));
  fireEvent.click(await screen.findByText("Move files"));
  const mixed = (await screen.findByText("src")).closest("summary")!;
  expect(mixed.querySelector(".text-success")?.textContent).toBe("+");
  expect(mixed.querySelector(".text-destructive")?.textContent).toBe("−");
  expect(screen.getByText("old").closest("summary")?.className).toContain("text-destructive");
  expect(screen.getByText("new").closest("summary")?.className).toContain("text-success");
  for (const name of ["start.py", "edit.py"]) {
    expect(screen.getByText(name).closest("button")?.className).toContain("text-success");
  }
  const deleted = screen.getByText("obsolete.py").closest("button")!;
  const scroll = vi.fn();
  screen.getByText("src/old/obsolete.py").closest("article")!.scrollIntoView = scroll;
  fireEvent.click(deleted);
  expect(scroll).toHaveBeenCalled();
  expect(deleted.getAttribute("aria-current")).toBe("true");
  expect(deleted.className).toContain("text-destructive");
});

it("refreshes the collapsed count and distinguishes an empty history from a missing one", async () => {
  const count = vi.spyOn(scmApi, "threadCommits").mockResolvedValueOnce([])
    .mockResolvedValueOnce(Array.from({ length: 12 }, (_, i) => ({
      id: String(i), parents: [], author: "A", email: "", date: 1, refs: [], subject: "Step " + i,
    }))).mockRejectedValue(new Error("not a repository"));
  const view = (revision: number, visible = true) => <ThreadCommits sessionId="alpha" folder="/checkout" visible={visible} row="" revision={revision} />;
  const { rerender } = render(view(1, false));
  expect(count).not.toHaveBeenCalled();
  rerender(view(1));
  expect(await screen.findByText("0")).toBeTruthy();
  rerender(view(2));
  expect(await screen.findByText("12")).toBeTruthy();
  fireEvent.click(screen.getByTestId("overview-commits"));
  expect(screen.getByText("Step 5")).toBeTruthy();
  expect(screen.getByText("Step 11")).toBeTruthy();
  fireEvent.focus(window);
  await waitFor(() => expect(screen.queryByText("Step 5")).toBeNull());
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
