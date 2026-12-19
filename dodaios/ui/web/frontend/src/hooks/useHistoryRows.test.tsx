import { act, cleanup, render, screen } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { completeChatHistory } from "@/lib/completeChatHistory";
import { useHistoryRows } from "./useHistoryRows";

function List({ total, id, opening = false, atEnd = true }: { total: number; id: string; opening?: boolean; atEnd?: boolean }) {
  const ref = useRef<HTMLDivElement | null>(null);
  const items = Array.from({ length: total }, (_, index) => id + index);
  const { shown, pending } = useHistoryRows(items, id, opening, ref, atEnd);
  return <div ref={ref} data-history-pending={pending || undefined}>
    {shown.map(text => <span key={text}>{text}</span>)}
  </div>;
}

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it("paints the newest rows immediately and restores the entire conversation between frames", () => {
  const view = render(<List total={6} id="a" opening />);
  view.rerender(<List total={150} id="a" />);
  expect(screen.queryByText("a0")).toBeNull();
  expect(screen.getByText("a149")).toBeTruthy();
  for (let i = 0; i < 10; i++) act(() => vi.advanceTimersToNextFrame());
  expect(screen.getByText("a0")).toBeTruthy();
  expect(view.container.querySelector("[data-history-pending]")).toBeNull();
  view.rerender(<List total={151} id="a" />);
  expect(screen.getByText("a0")).toBeTruthy();
});

it("makes pending rows reachable synchronously and drops scheduled work on a switch", () => {
  const view = render(<List total={250} id="a" />);
  act(() => vi.advanceTimersToNextFrame());
  view.rerender(<List total={300} id="b" />);
  expect(screen.queryByText("b0")).toBeNull();
  act(() => completeChatHistory());
  expect(screen.getByText("b0")).toBeTruthy();
  expect(screen.queryByText("a249")).toBeNull();
  act(() => vi.advanceTimersToNextFrame());
  expect(screen.getByText("b0")).toBeTruthy();
});

it("preserves the detached reader's position during repeated prepends", () => {
  const view = render(<div data-radix-scroll-area-viewport><List total={400} id="a" atEnd={false} /></div>);
  const viewport = view.container.firstElementChild as HTMLElement;
  viewport.scrollTop = 90;
  const rect = vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
    const index = this.tagName === "SPAN" ? Array.from(this.parentElement!.children).indexOf(this) : 0;
    return { top: index * 10 } as DOMRect;
  });
  try {
    act(() => vi.advanceTimersToNextFrame());
    expect(viewport.scrollTop).toBe(290);
    viewport.scrollTop -= 50;
    act(() => vi.advanceTimersToNextFrame());
    expect(viewport.scrollTop).toBe(440);
  } finally {
    rect.mockRestore();
  }
});

it("keeps compact overlays bounded to the newest page until scrolled near the top", () => {
  function CompactList({ total }: { total: number }) {
    const ref = useRef<HTMLDivElement | null>(null);
    const items = Array.from({ length: total }, (_, index) => `c${index}`);
    const { shown, pending } = useHistoryRows(items, "c", false, ref, true, false);
    return (
      <div data-radix-scroll-area-viewport>
        <div ref={ref} data-history-pending={pending || undefined}>
          {shown.map((text) => <span key={text}>{text}</span>)}
        </div>
      </div>
    );
  }
  const view = render(<CompactList total={150} />);
  const viewport = view.container.firstElementChild as HTMLElement;
  viewport.scrollTop = 500;
  for (let i = 0; i < 5; i++) act(() => vi.advanceTimersToNextFrame());
  // Still only the newest 20 rows mounted — no background rAF storm.
  expect(screen.getByText("c149")).toBeTruthy();
  expect(screen.queryByText("c129")).toBeNull();

  // Scrolling near the top loads the next page on demand.
  viewport.scrollTop = 50;
  act(() => { viewport.dispatchEvent(new Event("scroll")); });
  expect(screen.getByText("c129")).toBeTruthy();
  expect(screen.queryByText("c0")).toBeNull();
});

it("mounts further pages by itself while too little is mounted to scroll", () => {
  function ShortRows({ total }: { total: number }) {
    const ref = useRef<HTMLDivElement | null>(null);
    const items = Array.from({ length: total }, (_, index) => `s${index}`);
    const { shown, pending } = useHistoryRows(items, "s", false, ref, true, false);
    return (
      <div data-radix-scroll-area-viewport>
        <div ref={ref} data-history-pending={pending || undefined}>
          {shown.map((text) => <span key={text}>{text}</span>)}
        </div>
      </div>
    );
  }
  const view = render(<ShortRows total={150} />);
  const viewport = view.container.firstElementChild as HTMLElement;
  // A window 800 px high; every mounted row is 10 px high.
  Object.defineProperty(viewport, "clientHeight", { configurable: true, get: () => 800 });
  Object.defineProperty(viewport, "scrollHeight", {
    configurable: true,
    get: () => view.container.querySelectorAll("span").length * 10,
  });

  for (let i = 0; i < 12; i++) act(() => vi.advanceTimersToNextFrame());

  // 20 rows are 200 px: nothing to scroll. Pages follow until the window is
  // filled with room to scroll (more than 800 + 220 px, so 120 rows), not all 150.
  const mounted = view.container.querySelectorAll("span").length;
  expect(mounted).toBe(120);
  expect(screen.queryByText("s0")).toBeNull();
  expect(view.container.querySelector("[data-history-pending]")).not.toBeNull();
});

it("still mounts everything at once for a jump or a selection", () => {
  function CompactList({ total }: { total: number }) {
    const ref = useRef<HTMLDivElement | null>(null);
    const items = Array.from({ length: total }, (_, index) => `j${index}`);
    const { shown, pending } = useHistoryRows(items, "j", false, ref, true, false);
    return (
      <div data-radix-scroll-area-viewport>
        <div ref={ref} data-history-pending={pending || undefined}>
          {shown.map((text) => <span key={text}>{text}</span>)}
        </div>
      </div>
    );
  }
  const view = render(<CompactList total={150} />);
  for (let i = 0; i < 3; i++) act(() => vi.advanceTimersToNextFrame());
  expect(screen.queryByText("j0")).toBeNull();

  act(() => completeChatHistory());

  expect(screen.getByText("j0")).toBeTruthy();
  expect(view.container.querySelector("[data-history-pending]")).toBeNull();
});

