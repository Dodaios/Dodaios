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
  const graph = vi.spyOn(scmApi, "graph").mockResolvedValue({
    commits: [commit], more: false, head: id, incoming: [], outgoing: [], upstream: "",
  });
  const details = vi.spyOn(scmApi, "commit").mockResolvedValue({
    ...commit, committer: "A", committer_date: 1, message: "Fix tests", stat: "",
    files: [{ path: "test.py", original: "", letter: "M" }],
  });
  render(<ThreadCommits folder="/checkout" visible row="" revision={1} />);
  expect(graph).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByTestId("overview-commits"));
  fireEvent.click(await screen.findByText("Fix tests"));
  expect(graph).toHaveBeenCalledWith(folderViewId("/checkout"), "current", 0, 5, expect.anything());
  expect(await screen.findByText("test.py")).toBeTruthy();
  expect(details).toHaveBeenCalledWith(folderViewId("/checkout"), id);
});

it("saves hours as minutes and keeps drafts local to their thread", async () => {
  const requests: unknown[] = [];
  const fetcher = vi.fn(async (_url: string, init?: RequestInit) => {
    if (init?.body) requests.push(JSON.parse(String(init.body)));
    return { ok: true, json: async () => ({ loop: null }) };
  });
  vi.stubGlobal("fetch", fetcher);
  const view = render(<ThreadLoop sessionId="a" visible row="" />);
  fireEvent.click(await screen.findByTestId("overview-loop"));
  fireEvent.change(await screen.findByRole("textbox"), { target: { value: "Review" } });
  fireEvent.change(screen.getByRole("spinbutton"), { target: { value: "2" } });
  fireEvent.click(screen.getByText("Start loop"));
  await waitFor(() => expect(requests).toEqual([{ operation: "save", minutes: 120, prompt: "Review" }]));
  view.rerender(<ThreadLoop key="b" sessionId="b" visible row="" />);
  fireEvent.click(await screen.findByTestId("overview-loop"));
  expect((await screen.findByRole("textbox") as HTMLTextAreaElement).value).toBe("");
});
