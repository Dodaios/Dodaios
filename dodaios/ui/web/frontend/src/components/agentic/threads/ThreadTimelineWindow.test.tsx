import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useThreadTimelineWindow } from "./ThreadTimelineWindow";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("pins once per resize instead of forcing a layout for every text delta", () => {
  let resize!: () => void;
  vi.stubGlobal("ResizeObserver", class {
    constructor(callback: () => void) { resize = callback; }
    observe() {}
    disconnect() {}
  });
  const box = document.createElement("div");
  box.append(document.createElement("div"));
  const height = vi.fn(() => 800);
  Object.defineProperty(box, "scrollHeight", { get: height });
  const pinned = { current: true };
  const common = { pinned, scroller: { current: box }, bottomInset: 120, onResetAway: vi.fn() };
  const { rerender } = renderHook(
    ({ text, id }) => useThreadTimelineWindow({ ...common, items: [text], sessionId: id }),
    { initialProps: { text: "", id: "one" } },
  );
  expect(box.scrollTop).toBe(800);
  height.mockClear();
  for (let n = 1; n <= 10; n++) rerender({ text: "x".repeat(n), id: "one" });
  expect(height).not.toHaveBeenCalled();
  height.mockReturnValue(960);
  act(resize);
  expect(box.scrollTop).toBe(960);
  pinned.current = false;
  box.scrollTop = 42;
  act(resize);
  expect(box.scrollTop).toBe(42);
  rerender({ text: "new", id: "two" });
  expect(box.scrollTop).toBe(960);
});
