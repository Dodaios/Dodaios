import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { TurnItem } from "@/components/agentchat/reduce";
import { useEventStore } from "@/store/events";
import { useIdeChatStore } from "@/store/ideChat";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { useThreadChatStore } from "../../threads/threadModel";
import { openTurnReview, useTurnReview } from "../../threads/turnReview";
import { ChangesPanel } from "./ChangesPanel";
import { recordedRows } from "./reviewModel";

vi.mock("../../useSessionGitHub", () => ({ useThreadGitHub: () => ({ status: null }) }));
vi.mock("@/components/docs/CodeBlock", () => ({ reviewTokens: () => undefined }));

function turn(id: string, paths: string[]): TurnItem {
  return {
    type: "turn", id, provider: "local", model: "", effort: "", runner: "", status: "done",
    startedMs: 1, durationMs: 500, usage: null, liveUsage: null, costUsd: null, error: null,
    blocks: paths.map((path, i) => ({
      kind: "tool", name: i % 2 ? "edit_file" : "Edit", callId: id + i, isError: false, startedMs: 1,
      input: { file_path: path, old_string: "old", new_string: "next" }, output: "ok", approval: null, durationMs: 1,
    })),
  };
}

const main = { id: "app", name: "App", path: "/app" };
const first = turn("first", ["test/a.ts"]);
const second = turn("second", ["lib/a.ts", "lib/b.ts"]);
const selection = { projectId: "demo", sessionId: "thread" };

beforeEach(() => {
  useEventStore.setState({ activeSection: "agentic-ide" });
  useIdeThreadsStore.setState({ layout: "threads", selection });
  useIdeChatStore.setState({ threadWorkspace: main, workspaces: [] });
  const timeline = useThreadChatStore.getState().timeline;
  useThreadChatStore.setState({ activeSessionId: "thread", timeline: { ...timeline, items: [first, second] } });
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("/changes")) return Response.json({ available: true, branch: "topic",
      files: [{ path: "art.png", status: "added", added: null, removed: null }] });
    if (url.includes("/diff?")) return Response.json({ binary: true, hunks: [] });
    if (url.includes("/file-list")) return Response.json({ paths: ["config.ts"] });
    return Response.json({ text: "header\nnext" });
  }));
});
afterEach(() => {
  cleanup();
  useTurnReview.setState({ request: null });
  vi.unstubAllGlobals();
});

it("reviews exactly the chosen turn even before mount, changes scope and jumps to a folded file", async () => {
  openTurnReview(first, main.path, "thread");
  expect(useIdeSidePanelStore.getState().active).toBe("changes");
  render(<ChangesPanel />);
  const feed = within(screen.getByTestId("review-feed"));
  expect(feed.getByText("test/")).toBeTruthy();
  expect(feed.queryByText("lib/")).toBeNull();
  const scope = screen.getByLabelText("Compare");
  fireEvent.click(scope);
  fireEvent.click(await screen.findByRole("option", { name: "Entire thread" }));
  expect(feed.getAllByRole("article")).toHaveLength(3);
  fireEvent.click(screen.getByTitle("Side by side"));
  expect(feed.getAllByTestId("explorer-diff")[0].querySelector(".grid-cols-2")).toBeTruthy();
  fireEvent.click(screen.getByTitle("Collapse all diffs"));
  expect(feed.queryByTestId("explorer-diff")).toBeNull();
  fireEvent.change(screen.getByRole("textbox"), { target: { value: "LIB/B" } });
  fireEvent.click(within(screen.getByRole("navigation")).getByText("b.ts"));
  expect(await feed.findByTestId("explorer-diff")).toBeTruthy();
  expect(feed.getAllByRole("article")).toHaveLength(1);
  fireEvent.click(scope);
  const menu = await screen.findByRole("listbox");
  fireEvent.keyDown(menu, { key: "End" });
  fireEvent.keyDown(menu, { key: "Enter" });
  expect(await feed.findByText(/not text/)).toBeTruthy();
  fireEvent.click(screen.getByText("All files"));
  expect(await screen.findByText("config.ts")).toBeTruthy();
});

it("accepts a second selection while open and never leaks the previous session into a new one", async () => {
  render(<ChangesPanel />);
  expect(screen.getAllByRole("article")).toHaveLength(2);
  act(() => openTurnReview(first, main.path, "thread"));
  expect(screen.getAllByRole("article")).toHaveLength(1);
  act(() => useIdeThreadsStore.setState({ selection: { ...selection, sessionId: "other" } }));
  await waitFor(() => expect(screen.queryByText("test/")).toBeNull());
  expect(screen.queryByText("Selected turn")).toBeNull();
});

it("distinguishes identical basenames across roots, normalizes Windows paths and leaves outside edits unbound", () => {
  const local = { ...main, path: "C:\\App" };
  const rows = recordedRows(["src/a.ts", "c:/app/src/a.ts", "D:/Other/src/a.ts", "C:/App/../private.ts"].map((path) =>
    ({ path, added: 2, removed: 1, files: [], atMs: 1 })), local, [{ id: "other", path: "D:/Other", name: "Other" }]);
  expect(rows.map((row) => [row.project?.id, row.added])).toEqual([["app", 4], ["other", 2], [undefined, 2]]);
});

it("keeps historical code when today's file cannot be read", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("gone")));
  render(<ChangesPanel />);
  expect((await screen.findAllByText("next")).length).toBe(2);
  expect(screen.queryByText("Open PR")).toBeNull();
});

it("shows the whole file with the change in place from a gap or the header toggle, and back", async () => {
  const timeline = useThreadChatStore.getState().timeline;
  useThreadChatStore.setState({ timeline: { ...timeline, items: [turn("solo", ["src/full.ts"])] } });
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ text: "l1\nl2\nl3\nnext\nl5\nl6\n" })));
  render(<ChangesPanel />);
  fireEvent.click(await screen.findByText("3 unchanged lines"));
  expect(await screen.findByText("l6")).toBeTruthy();
  const rows = [...screen.getByTestId("explorer-diff").querySelectorAll("[data-kind]")];
  expect(rows.map((row) => row.getAttribute("data-kind") + ":" + row.lastElementChild?.textContent))
    .toEqual(["ctx:l1", "ctx:l2", "ctx:l3", "del:old", "add:next", "ctx:l5", "ctx:l6"]);
  const toggle = screen.getByTestId("review-full-file");
  expect(toggle.getAttribute("aria-pressed")).toBe("true");
  expect(screen.queryByTestId("diff-expand-context")).toBeNull();
  fireEvent.click(toggle);
  expect(screen.queryByText("l6")).toBeNull();
  expect(screen.getByText("3 unchanged lines")).toBeTruthy();
});
