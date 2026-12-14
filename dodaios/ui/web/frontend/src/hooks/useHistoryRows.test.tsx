import { act, cleanup, render, screen } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { completeChatHistory } from "@/lib/completeChatHistory";
import { useHistoryRows } from "./useHistoryRows";

function List({ total, id, opening = false }: { total: number; id: string; opening?: boolean }) {
  const ref = useRef<HTMLDivElement | null>(null);
  const items = Array.from({ length: total }, (_, index) => id + index);
  const { shown, pending } = useHistoryRows(items, id, opening, ref);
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
