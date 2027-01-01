import { cleanup, fireEvent, render } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const schedule = vi.hoisted(() => ({ calls: 0, cancels: 0, syntax: vi.fn() }));
vi.mock("@/components/agentic/editor/filePrefetch", () => ({
  warmSyntax: schedule.syntax,
  scheduleSideFileWarmup: () => { schedule.calls += 1; return () => { schedule.cancels += 1; }; },
}));

import { useSideFileWarmup } from "./useSideFileWarmup";

function Timeline({ withFile }: { withFile: boolean }) {
  const scroller = useRef<HTMLDivElement | null>(null);
  useSideFileWarmup(scroller, withFile ? 1 : 0);
  return <div ref={scroller}>
    <p>An answer</p>
    {withFile && ["config.py", "hello.c", "script.rb"].map(path =>
      <a key={path} data-testid="chat-path-link" data-file-ref="file" data-file-path={path} href="#x">{path}</a>)}
  </div>;
}

beforeEach(() => { schedule.calls = 0; schedule.cancels = 0; });
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it("prepares the editor only for a conversation that names a file", () => {
  const view = render(<Timeline withFile={false} />);
  expect(schedule.calls).toBe(0);
  view.rerender(<Timeline withFile />);
  expect(schedule.calls).toBe(1);
  view.unmount();
  // Leaving the thread cancels a warm-up that has not run yet.
  expect(schedule.cancels).toBe(1);
});

it("only prepares the next visible grammar on idle and cancels pending guesses", () => {
  const idle = vi.fn().mockReturnValue(7);
  const cancel = vi.fn();
  vi.stubGlobal("requestIdleCallback", idle);
  vi.stubGlobal("cancelIdleCallback", cancel);
  const view = render(<Timeline withFile />);
  const first = view.getByText("config.py");
  const second = view.getByText("hello.c");
  vi.spyOn(first.parentElement!, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 200, 120));
  vi.spyOn(second, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 20, 100, 20));
  fireEvent.click(first);
  expect(schedule.syntax).not.toHaveBeenCalled();
  idle.mock.calls[0][0]();
  expect(schedule.syntax).toHaveBeenCalledExactlyOnceWith("hello.c");
  fireEvent.click(first);
  fireEvent.click(second);
  expect(cancel).toHaveBeenCalledWith(7);
  view.unmount();
  expect(cancel).toHaveBeenCalledTimes(2);
});
