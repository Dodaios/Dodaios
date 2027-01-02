import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { EMPTY_TIMELINE, reduceEvents } from "@/components/agentchat/reduce";
import { useEventStore } from "@/store/events";
import { ThreadTimeline } from "./ThreadTimeline";

function show(before = "saved-tree", disabled = false) {
  const { items } = reduceEvents(EMPTY_TIMELINE, [
    { seq: 1, ts_ms: 10, kind: "turn_started", payload: { turn_id: "one", runner: "local" } },
    { seq: 2, ts_ms: 20, kind: "turn_finished", payload: { turn_id: "one", status: "done" } },
    { seq: 3, ts_ms: 30, kind: "checkpoint_created", payload: { turn_id: "one", ref: "checkpoint", before, workspace: "folder", files_changed: 1 } },
    { seq: 4, ts_ms: 40, kind: "user_message", payload: { text: "Keep this later work" } },
  ]);
  render(<ThreadTimeline items={items} sessionId="session" bottomInset={0} revertDisabled={disabled} />);
}

const changes = { actions: [], redo: false, files: [{ path: "app.py", edits: [
  { key: "0.0", old: 0, new: 0, removed: "old", added: "new" },
  { key: "0.1", old: 1, new: 1, removed: "one", added: "two" },
] }] };
const review = { conflicts: [], state: "state", token: "signed", files: [{ path: "app.py", patch: "--- a\n+++ b\n-new\n+old\n" }] };
const response = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const button = (name: string) => screen.findByRole("button", { name });

async function selectFirst() {
  fireEvent.click(await button("Time machine"));
  fireEvent.click(await screen.findByRole("checkbox", { name: "app.py · Line 1" }));
  fireEvent.click(await button("Preview changes"));
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("files behind a content filter of the repository", () => {
  const files = ["docs/a.key", ...Array.from({ length: 9 }, (_, i) => `docs/${i}.key`)];

  it("are named before anything can be undone", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(response({ ...changes, files: [], left_out: files }));
    show();
    fireEvent.click(await button("Time machine"));
    const note = await screen.findByText(/^Not shown, behind this repository's own content filter/);
    expect(note.textContent).toContain("docs/a.key, docs/0.key");
    expect(note.textContent).toContain("docs/6.key +2");
  });

  it("are named by the diff and the way back of an older checkpoint", async () => {
    const toasts = vi.spyOn(useEventStore.getState(), "pushToast");
    const fetch = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(response({ files: [], patch: "", left_out: ["docs/a.key"] }))
      .mockResolvedValueOnce(response({ checkpoints: [] }))
      .mockResolvedValueOnce(response({ restore_code: true, restored_count: 0, not_restored: ["docs/a.key"] }));
    show("");
    fireEvent.click(screen.getByTestId("thread-turn-diff-btn"));
    expect(await screen.findByText("Not shown, behind this repository's own content filter or marked as unchanged in Git: docs/a.key")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    fireEvent.click(screen.getByTestId("thread-revert-turn"));
    fireEvent.click(await screen.findByTestId("revert-confirm-button"));
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(3));
    await waitFor(() => expect(toasts).toHaveBeenCalledWith("warning", "Not restored, behind this repository's own content filter or marked as unchanged in Git: docs/a.key"));
  });

  it("stay named in the thread after the way back", () => {
    const { items } = reduceEvents(EMPTY_TIMELINE, [{ seq: 1, ts_ms: 10, kind: "checkpoint_reverted",
      payload: { turn_id: "one", restore_code: true, restored_count: 2, not_restored: ["docs/a.key"] } }]);
    render(<ThreadTimeline items={items} sessionId="session" bottomInset={0} />);
    expect(screen.getByTestId("checkpoint-reverted-notice").textContent).toContain(
      "(2 file(s) restored). Not restored, behind this repository's own content filter or marked as unchanged in Git: docs/a.key");
  });
});

describe("time machine in a reopened thread", () => {
  it("only sends selected IDs, requires preview and drops stale authorization", async () => {
    const fetch = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(response(changes))
      .mockResolvedValueOnce(response(review))
      .mockResolvedValueOnce(response({ detail: "stale" }, 409));
    show();
    expect(fetch).not.toHaveBeenCalled();
    await selectFirst();
    expect((await screen.findByTestId("time-effect")).textContent).toContain("+old");
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(JSON.parse(String(fetch.mock.calls[1][1]?.body))).toEqual({ selected: ["0.0"], decisions: {}, source: "turn" });
    fireEvent.click(await button("Undo changes"));
    expect((await screen.findByRole("alert")).textContent).toContain("Nothing was written");
    expect(JSON.parse(String(fetch.mock.calls[2][1]?.body)).token).toEqual("signed");
    expect(screen.queryByTestId("time-effect")).toBeNull();
    expect(screen.getByText("Keep this later work")).toBeTruthy();
  });

  it("prevents apply on conflict and cancel sends nothing", async () => {
    const fetch = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(response(changes))
      .mockResolvedValueOnce(response({ token: "", state: "state", files: [], conflicts: [
        { path: "app.py", key: "0.0", start: 0, current: "manual", restore: "old" },
      ] }));
    show();
    await selectFirst();
    await screen.findByText("manual");
    expect((await button("Preview changes")).hasAttribute("disabled")).toBe(true);
    fireEvent.click(screen.getByText("Keep current"));
    fireEvent.click(await button("Cancel"));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it("previews the recorded undo selected from the history menu before redo", async () => {
    const history = { ...changes, actions: [{ id: "undo-1", redo: true, time: 1000 }] };
    const fetch = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(response(history))
      .mockResolvedValueOnce(response({ ...history, redo: true }))
      .mockResolvedValueOnce(response(review));
    show();
    fireEvent.click(await button("Time machine"));
    fireEvent.click(await screen.findByRole("combobox", { name: "Change history" }));
    fireEvent.click(await screen.findByRole("option", { name: /Redo changes/ }));
    await waitFor(() => expect(screen.getByText("Selected changes · 2")).toBeTruthy());
    fireEvent.click(await button("Preview changes"));
    expect(await button("Redo changes")).toBeTruthy();
    expect(fetch).toHaveBeenCalledTimes(3);
    expect(JSON.parse(String(fetch.mock.calls[2][1]?.body))).toEqual({
      source: "undo-1", selected: ["0.0", "0.1"], decisions: {},
    });
  });

  it("locks apply while another turn runs", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(response(changes)).mockResolvedValueOnce(response(review));
    show("tree", true);
    await selectFirst();
    expect((await button("Wait for the running turn")).hasAttribute("disabled")).toBe(true);
  });

  it("calls out approximate legacy diffs without offering selective undo", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(response({ files: [], patch: "" }));
    show("");
    expect(screen.queryByTestId("turn-time-machine")).toBeNull();
    fireEvent.click(screen.getByTestId("thread-turn-diff-btn"));
    expect(await screen.findByText(/may include other work/)).toBeTruthy();
    await screen.findByText(/No file changes/);
  });
});

it("opens a saved chat entry on its own operation with a fresh preview and no automatic write", async () => {
  const action = "1797789255430000000-1";
  const request = vi.spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(response({ ...changes, actions: [{ id: action, redo: true, time: 1797789255430 }], redo: true }))
    .mockResolvedValueOnce(response(review))
    .mockResolvedValueOnce(response({ action: "1797789255500000000-0" }));
  const { items } = reduceEvents(EMPTY_TIMELINE, [
    { seq: 1, ts_ms: 10, kind: "user_message", payload: { text: "Later question" } },
    { seq: 2, ts_ms: 20, kind: "notice", payload: {
      kind: "turn_edit", turn_id: "one", action, redo: true, file: "app.py", count: 1,
    } },
  ]);
  render(<ThreadTimeline items={items} sessionId="session" bottomInset={0} />);
  expect(request).not.toHaveBeenCalled();
  expect(screen.getByTestId("turn-edit-notice").textContent).toContain("app.py");
  fireEvent.click(screen.getByTestId("turn-edit-review"));
  await screen.findByTestId("time-effect");
  expect(request.mock.calls[0][0]).toBe("/api/agent-chat/sessions/session/checkpoints/one/changes?source=" + action);
  expect(JSON.parse(String(request.mock.calls[1][1]?.body))).toEqual({
    source: action, selected: ["0.0", "0.1"], decisions: {},
  });
  expect(request).toHaveBeenCalledTimes(2);
  fireEvent.click(await button("Redo changes"));
  await screen.findByRole("status");
  expect(JSON.parse(String(request.mock.calls[2][1]?.body)).token).toBe("signed");
  expect(screen.getByText("Later question")).toBeTruthy();
});
