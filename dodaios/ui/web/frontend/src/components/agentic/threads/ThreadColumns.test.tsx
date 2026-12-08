import { act, cleanup, createEvent, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

let useIdeThreadsStore: typeof import("@/store/ideThreads").useIdeThreadsStore;
let ThreadColumns: typeof import("./ThreadColumns").ThreadColumns;
let THREAD_DRAG_MIME: typeof import("./threadModel").THREAD_DRAG_MIME;
let THREAD_PROJECT_DRAG_MIME: typeof import("./threadModel").THREAD_PROJECT_DRAG_MIME;
let setDraggedThread: typeof import("./threadModel").setDraggedThread;
let useThreadChat: typeof import("./threadModel").useThreadChat;

beforeAll(async () => {
  vi.resetModules();
  // Each column shows which thread its own store would open; the real view is tested on its own.
  vi.doMock("./ThreadView", () => ({
    ThreadView: ({ column, onScreen }: { column?: { sessionId: string }; onScreen: boolean }) => {
      const store = useThreadChat();
      return <div data-testid="view" data-thread={column?.sessionId ?? "main"} data-store={String(Boolean(store))} data-on-screen={String(onScreen)} />;
    },
  }));

  vi.doMock("./PaneColumn", () => ({
    PaneColumn: ({ pane, onScreen }: { pane: { name: string }; onScreen: boolean }) =>
      <div data-testid="pane" data-name={pane.name} data-on-screen={String(onScreen)} />,
  }));

  ({ useIdeThreadsStore } = await import("@/store/ideThreads"));
  ({ ThreadColumns } = await import("./ThreadColumns"));
  ({ THREAD_DRAG_MIME, THREAD_PROJECT_DRAG_MIME, setDraggedThread, useThreadChat } = await import("./threadModel"));
});

afterAll(() => {
  vi.doUnmock("./ThreadView");
  vi.doUnmock("./PaneColumn");
  vi.resetModules();
});

/** A drag that carries a thread, the way a sidebar row starts one. */
function threadDrag(sessionId: string, projectId: string) {
  const data: Record<string, string> = { [THREAD_DRAG_MIME]: sessionId, [THREAD_PROJECT_DRAG_MIME]: projectId };
  return {
    types: Object.keys(data),
    getData: (type: string) => data[type] ?? "",
    setData: () => undefined,
    dropEffect: "none",
    effectAllowed: "move",
  };
}

/** Lay the columns out 400px wide each, left to right; jsdom measures nothing. */
function layOut() {
  screen.getByTestId("thread-columns").querySelectorAll<HTMLElement>("[data-thread-column]").forEach((cell, index) => {
    cell.getBoundingClientRect = () => ({ left: index * 400, right: index * 400 + 400, width: 400, top: 0, bottom: 800, height: 800, x: index * 400, y: 0, toJSON: () => ({}) });
  });
}

function dropAt(sessionId: string, clientX: number) {
  const box = screen.getByTestId("thread-columns");
  setDraggedThread(sessionId);
  const dataTransfer = threadDrag(sessionId, "p1");
  // jsdom has no DragEvent: the pointer's x is set on the plain event by hand.
  for (const kind of ["dragOver", "drop"] as const) {
    const event = createEvent[kind](box, { dataTransfer });
    Object.defineProperty(event, "clientX", { value: clientX });
    fireEvent(box, event);
  }
}

function renderColumns() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><ThreadColumns onScreen /></QueryClientProvider>);
}

const shown = () => screen.getAllByTestId("view").map((view) => view.dataset.thread);

describe("ThreadColumns", () => {
  beforeEach(() => {
    localStorage.clear();
    useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" }, pane: null, split: [], mainAt: 0 });
  });
  afterEach(() => {
    cleanup();
    setDraggedThread(null);
  });

  it("shows a terminal agent over the main thread, which stays mounted underneath", () => {
    useIdeThreadsStore.setState({ split: [{ sessionId: "s2", projectId: "p1" }], mainAt: 0 });
    renderColumns();
    const main = screen.getAllByTestId("view")[0];
    act(() => useIdeThreadsStore.getState().openPane({ historyId: "h1", workspaceId: "w1", name: "T1" }));
    const pane = screen.getByTestId("pane");
    expect(screen.getByTestId("thread-column-main").contains(pane)).toBe(true);
    expect(pane.dataset).toMatchObject({ name: "T1", onScreen: "true" });
    // The same thread view, hidden and off screen; the side column is untouched.
    expect(screen.getAllByTestId("view")[0]).toBe(main);
    expect(main.parentElement?.classList.contains("invisible")).toBe(true);
    expect(screen.getAllByTestId("view").map((view) => view.dataset.onScreen)).toEqual(["false", "true"]);

    act(() => useIdeThreadsStore.getState().closePane());
    expect(screen.queryByTestId("pane")).toBeNull();
    expect(screen.getAllByTestId("view")[0]).toBe(main);
    expect(main.parentElement?.classList.contains("invisible")).toBe(false);
    expect(main.dataset.onScreen).toBe("true");
  });

  it("leads to the thread again whenever one is opened, also the one underneath", () => {
    const store = useIdeThreadsStore.getState;
    const ways: [string, () => void][] = [
      ["the thread underneath", () => store().openThread("s1", "p1")],
      ["another thread", () => store().openThread("s3", "p1")],
      ["a new thread", () => store().newThread("p1")],
      ["a team", () => store().openTeam("team", "p1")],
      ["a new team", () => store().newTeam("p1")],
      ["a member's thread", () => store().openMemberThread("s4", "p1", "team")],
    ];
    for (const [name, go] of ways) {
      store().openPane({ historyId: "h1", workspaceId: "w1", name: "T1" });
      go();
      expect(store().pane, name).toBeNull();
    }
    // A thread that finishes being created in the background does not close what was opened since.
    store().openPane({ historyId: "h1", workspaceId: "w1", name: "T1" });
    store().adoptThread("s5", "p1");
    expect(store().pane).not.toBeNull();
  });

  it("opens a thread dropped on the right half next to the main one, and on the left half before it", () => {
    renderColumns();
    expect(shown()).toEqual(["main"]);
    layOut();
    act(() => dropAt("s2", 300));
    expect(shown()).toEqual(["main", "s2"]);
    layOut();
    act(() => dropAt("s3", 100));
    expect(shown()).toEqual(["s3", "main", "s2"]);
  });

  it("ignores a drop of the main column's own thread and closes side columns from their header", () => {
    renderColumns();
    layOut();
    act(() => dropAt("s1", 300));
    expect(shown()).toEqual(["main"]);
    layOut();
    act(() => dropAt("s2", 300));
    fireEvent.click(screen.getByTestId("thread-column-close-s2"));
    expect(shown()).toEqual(["main"]);
  });
});
