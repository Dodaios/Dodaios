import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { TimelineItem } from "@/components/agentchat/reduce";
import { ThreadTimeline } from "./ThreadTimeline";
import { clearThreadScrollMemory } from "./ThreadTimelineWindow";

const user = (id: string, text: string): TimelineItem => ({
  type: "user",
  id,
  text,
  attachments: [],
  tsMs: 1,
});

const reply = (id: string, text: string): TimelineItem => ({
  type: "turn",
  id,
  provider: "claude-api",
  model: "",
  effort: "",
  runner: "",
  status: "done",
  blocks: [{ kind: "text", id: `${id}-t`, text }],
  startedMs: 2,
  durationMs: 1000,
  usage: null,
  liveUsage: null,
  costUsd: null,
  error: null,
});

function setMetrics(box: HTMLElement, { scrollHeight, clientHeight }: { scrollHeight: number; clientHeight: number }) {
  Object.defineProperty(box, "scrollHeight", { configurable: true, value: scrollHeight });
  Object.defineProperty(box, "clientHeight", { configurable: true, value: clientHeight });
}

beforeEach(() => {
  clearThreadScrollMemory();
});

afterEach(() => {
  cleanup();
  clearThreadScrollMemory();
  vi.restoreAllMocks();
});

describe("ThreadTimeline scroll restoration and quick jump button", () => {
  it("lands at the very bottom when switching to a thread, even across layout growth", async () => {
    const first = [user("a1", "first thread"), reply("a2", "answer a")];
    const second = Array.from({ length: 20 }, (_, i) => user(`b${i}`, `message ${i}`));
    const { rerender } = render(<ThreadTimeline items={first} sessionId="a" bottomInset={120} />);
    const box = screen.getByTestId("thread-timeline");
    setMetrics(box, { scrollHeight: 1000, clientHeight: 400 });

    // Switch to thread B while it is still loading (empty items).
    rerender(<ThreadTimeline items={[]} sessionId="b" bottomInset={120} />);
    setMetrics(box, { scrollHeight: 400, clientHeight: 400 });
    box.scrollTop = 0;
    fireEvent.scroll(box);

    // Items arrive for thread B (first trimmed to opening tail, then expanded).
    setMetrics(box, { scrollHeight: 1600, clientHeight: 400 });
    rerender(<ThreadTimeline items={second} sessionId="b" bottomInset={120} />);
    expect(box.scrollTop).toBe(1600);

    // Simulate layout growth (e.g. opening tail expanding to full history) firing a scroll event
    // before ResizeObserver runs: it must stay pinned at the bottom and not show the button.
    setMetrics(box, { scrollHeight: 4800, clientHeight: 400 });
    fireEvent.scroll(box);
    expect(box.scrollTop).toBe(4800);
    expect(screen.queryByTestId("thread-scroll-end")).toBeNull();

    // Wait for the full history to settle and confirm we are still pinned at the bottom.
    expect(await screen.findByText("message 0")).toBeTruthy();
    expect(box.scrollTop).toBe(4800);
    expect(screen.queryByTestId("thread-scroll-end")).toBeNull();
  });

  it("keeps a delegated task visible through delayed history without changing normal thread opens", () => {
    const parent = [user("u1", "Parent"), reply("p1", "Parent answer")];
    const task = user("prompt:child", "Check the plan");
    const { rerender } = render(<ThreadTimeline items={parent} sessionId="parent" bottomInset={120} />);
    const box = screen.getByTestId("thread-timeline");
    setMetrics(box, { scrollHeight: 400, clientHeight: 400 });
    rerender(<ThreadTimeline items={[task]} showTaskFirst sessionId="child" bottomInset={120} />);
    setMetrics(box, { scrollHeight: 2400, clientHeight: 400 });
    rerender(<ThreadTimeline items={[task, reply("work", "Full report")]} showTaskFirst sessionId="child" bottomInset={120} />);
    expect(box.scrollTop).toBe(0);
    expect(screen.getByTestId("thread-scroll-end")).toBeTruthy();
    box.scrollTop = 640;
    fireEvent.scroll(box);
    rerender(<ThreadTimeline items={parent} sessionId="parent" bottomInset={120} />);
    expect(box.scrollTop).toBe(2400);
    rerender(<ThreadTimeline items={[task, reply("work", "Report")]} showTaskFirst sessionId="child" bottomInset={120} />);
    expect(box.scrollTop).toBe(640);
  });

  it("remembers a scrolled-up position per thread and restores it on return while new messages arrive", () => {
    const threadA = Array.from({ length: 12 }, (_, i) => user(`a${i}`, `thread-a-${i}`));
    const threadB = Array.from({ length: 12 }, (_, i) => user(`b${i}`, `thread-b-${i}`));

    const { rerender } = render(<ThreadTimeline items={threadA} sessionId="a" bottomInset={120} />);
    const box = screen.getByTestId("thread-timeline");
    setMetrics(box, { scrollHeight: 3000, clientHeight: 500 });
    box.scrollTop = 2500;
    fireEvent.scroll(box);
    expect(screen.queryByTestId("thread-scroll-end")).toBeNull();

    // User scrolls up in thread A.
    box.scrollTop = 640;
    fireEvent.scroll(box);
    expect(screen.getByTestId("thread-scroll-end")).toBeTruthy();

    // Streaming continues in thread A while scrolled up: must NOT yank back to bottom.
    setMetrics(box, { scrollHeight: 3600, clientHeight: 500 });
    rerender(<ThreadTimeline items={[...threadA, reply("a-live", "streaming...")]} sessionId="a" bottomInset={120} />);
    expect(box.scrollTop).toBe(640);
    expect(screen.getByTestId("thread-scroll-end")).toBeTruthy();

    // Switch to thread B (never scrolled up): must land at the very bottom, no jump button.
    setMetrics(box, { scrollHeight: 2800, clientHeight: 500 });
    rerender(<ThreadTimeline items={threadB} sessionId="b" bottomInset={120} />);
    expect(box.scrollTop).toBe(2800);
    expect(screen.queryByTestId("thread-scroll-end")).toBeNull();

    // Switch back to thread A (which kept growing in the background): must restore 640 and show jump button.
    const threadAGrown = [...threadA, reply("a-live", "streaming..."), reply("a-more", "more output")];
    setMetrics(box, { scrollHeight: 4200, clientHeight: 500 });
    rerender(<ThreadTimeline items={threadAGrown} sessionId="a" bottomInset={120} />);
    expect(box.scrollTop).toBe(640);
    expect(screen.getByTestId("thread-scroll-end")).toBeTruthy();
  });

  it("keeps the saved reading position until an opening excerpt is replaced by the real history", () => {
    const history = Array.from({ length: 12 }, (_, i) => user("real-" + i, "message " + i));
    const { rerender } = render(<ThreadTimeline items={history} sessionId="long" bottomInset={120} />);
    const box = screen.getByTestId("thread-timeline");
    setMetrics(box, { scrollHeight: 4200, clientHeight: 500 });
    box.scrollTop = 740;
    fireEvent.scroll(box);
    rerender(<ThreadTimeline items={[user("other", "other")]} sessionId="short" bottomInset={120} />);
    setMetrics(box, { scrollHeight: 500, clientHeight: 500 });
    box.scrollTop = 0;
    rerender(<ThreadTimeline items={[user("preview", "message 11")]} opening sessionId="long" bottomInset={120} />);
    fireEvent.scroll(box);
    setMetrics(box, { scrollHeight: 4200, clientHeight: 500 });
    rerender(<ThreadTimeline items={history} sessionId="long" bottomInset={120} />);
    expect(box.scrollTop).toBe(740);
    expect(screen.getByTestId("thread-scroll-end")).toBeTruthy();

    // A real user send still overrides the saved position after replay.
    rerender(<ThreadTimeline items={[...history, user("sent", "new message")]} sessionId="long" bottomInset={120} />);
    expect(box.scrollTop).toBe(4200);
  });

  it("jumps straight to the bottom on quick-button click and clears saved scroll memory", () => {
    const threadA = Array.from({ length: 12 }, (_, i) => user(`a${i}`, `thread-a-${i}`));
    const threadB = [user("b0", "thread-b-0")];

    const { rerender } = render(<ThreadTimeline items={threadA} sessionId="a" bottomInset={120} />);
    const box = screen.getByTestId("thread-timeline");
    const scrollTo = vi.fn(({ top }: ScrollToOptions) => {
      if (typeof top === "number") box.scrollTop = top;
    });
    box.scrollTo = scrollTo as unknown as typeof box.scrollTo;
    setMetrics(box, { scrollHeight: 3000, clientHeight: 500 });
    box.scrollTop = 2500;
    fireEvent.scroll(box);

    // Scroll up: quick button appears.
    box.scrollTop = 400;
    fireEvent.scroll(box);
    const button = screen.getByTestId("thread-scroll-end");
    expect(button).toBeTruthy();

    // Click quick button: scrolls to bottom, hides button, clears saved scroll.
    act(() => {
      fireEvent.click(button);
    });
    expect(scrollTo).toHaveBeenCalledWith({ top: 3000, behavior: "smooth" });
    expect(box.scrollTop).toBe(3000);
    expect(screen.queryByTestId("thread-scroll-end")).toBeNull();

    // Switch away to B and back to A: now lands at the very bottom!
    rerender(<ThreadTimeline items={threadB} sessionId="b" bottomInset={120} />);
    setMetrics(box, { scrollHeight: 3400, clientHeight: 500 });
    rerender(<ThreadTimeline items={[...threadA, reply("a-end", "done")]} sessionId="a" bottomInset={120} />);
    expect(box.scrollTop).toBe(3400);
    expect(screen.queryByTestId("thread-scroll-end")).toBeNull();
  });

  it("snaps back to the bottom when the user sends a new message while scrolled up", () => {
    const initial = Array.from({ length: 10 }, (_, i) => user(`u${i}`, `prompt ${i}`));
    const { rerender } = render(<ThreadTimeline items={initial} sessionId="s1" bottomInset={120} />);
    const box = screen.getByTestId("thread-timeline");
    setMetrics(box, { scrollHeight: 2400, clientHeight: 500 });
    box.scrollTop = 1900;
    fireEvent.scroll(box);

    // Scroll up.
    box.scrollTop = 300;
    fireEvent.scroll(box);
    expect(screen.getByTestId("thread-scroll-end")).toBeTruthy();

    // User sends a new message.
    setMetrics(box, { scrollHeight: 2700, clientHeight: 500 });
    rerender(<ThreadTimeline items={[...initial, user("u-new", "next prompt")]} sessionId="s1" bottomInset={120} />);
    expect(box.scrollTop).toBe(2700);
    expect(screen.queryByTestId("thread-scroll-end")).toBeNull();
  });
});
