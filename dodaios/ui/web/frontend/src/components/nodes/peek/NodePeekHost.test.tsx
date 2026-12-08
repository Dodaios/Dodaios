/**
 * The node window before its content is there.
 *
 * The window's chunk can still be on its way when the click comes (the first
 * seconds after the app started, a slow disk). The click must not wait for
 * it: the window's frame, the node's name and the ways out are drawn at once
 * from the entry bundle. Here the chunk never arrives, which is the slowest
 * case there is.
 */
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";

let useNodePeek: typeof import("@/store/nodePeek").useNodePeek;
let NodePeekHost: typeof import("./NodePeekHost").NodePeekHost;
let PEEK_FRAME_CLASS: typeof import("./peekFrame").PEEK_FRAME_CLASS;
let PEEK_HOST_CLASS: typeof import("./peekFrame").PEEK_HOST_CLASS;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("./peekFrame", async () => ({
    ...(await vi.importActual<typeof import("./peekFrame")>("./peekFrame")),
    // Never resolves: the window's content does not arrive in these tests.
    loadNodePeekWindow: () => new Promise(() => undefined),
  }));
  ({ useNodePeek } = await import("@/store/nodePeek"));
  ({ NodePeekHost } = await import("./NodePeekHost"));
  ({ PEEK_FRAME_CLASS, PEEK_HOST_CLASS } = await import("./peekFrame"));
});

afterAll(() => {
  vi.doUnmock("./peekFrame");
  vi.resetModules();
});

const PLAN = "run-1::tasks/report/artifacts/files/plan.html";

beforeEach(() => {
  useNodePeek.setState({ peek: null, touched: {} });
});

afterEach(() => {
  cleanup();
  useNodePeek.setState({ peek: null, touched: {} });
});

describe("the node window while its content loads", () => {
  it("is on screen at the click: the frame, the node's name and a close button", () => {
    render(<NodePeekHost />);
    expect(screen.queryByTestId("node-peek-loading")).toBeNull();
    act(() => useNodePeek.getState().open(PLAN, { title: "Business plan v1" }));
    // No waiting: the same render that took the click drew the panel.
    const frame = screen.getByRole("region");
    expect(frame.getAttribute("aria-busy")).toBe("true");
    expect(frame.getAttribute("aria-label")).toBe("Business plan v1");
    expect(frame.textContent).toContain("Business plan v1");
    // The frame the content will stand in, so nothing moves when it arrives.
    expect(frame.className).toBe(PEEK_FRAME_CLASS);
  });

  it("names a node the click gave no name by its file", () => {
    render(<NodePeekHost />);
    act(() => useNodePeek.getState().open(PLAN));
    expect(screen.getByRole("region").getAttribute("aria-label")).toBe("plan.html");
  });

  it("can be left at once: the close button and Escape", () => {
    render(<NodePeekHost />);
    act(() => useNodePeek.getState().open(PLAN));
    fireEvent.click(screen.getByTestId("node-peek-loading-close"));
    expect(screen.queryByTestId("node-peek-loading")).toBeNull();

    act(() => useNodePeek.getState().open(PLAN));
    fireEvent.keyDown(window, { key: "Escape" });
    expect(useNodePeek.getState().peek).toBeNull();
  });

  it("docks cleanly without a dimming scrim, blur or entrance animation on the outer host", () => {
    expect(PEEK_HOST_CLASS).not.toContain("bg-scrim");
    expect(PEEK_HOST_CLASS).not.toContain("blur");
    for (const classes of [PEEK_HOST_CLASS, PEEK_FRAME_CLASS]) {
      expect(classes).not.toContain("animate-");
      expect(classes).not.toContain("duration-");
    }
  });
});
