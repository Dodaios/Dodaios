import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { TimelineItem, TurnItem, UserItem } from "@/components/agentchat/reduce";
import { ThreadPromptRail, promptMarks } from "./ThreadPromptRail";

function user(id: string, text: string, extra: Partial<UserItem> = {}): UserItem {
  return { type: "user", id, text, attachments: [], tsMs: 0, ...extra };
}

function turn(id: string, texts: string[], extra: Partial<TurnItem> = {}): TurnItem {
  return {
    type: "turn", id, provider: "p", model: "m", effort: "", runner: "r", status: "done",
    blocks: texts.map((text, i) => ({ kind: "text" as const, id: `${id}-t${i}`, text })),
    startedMs: 0, durationMs: 1, usage: null, liveUsage: null, costUsd: null, error: null, ...extra,
  };
}

const ITEMS: TimelineItem[] = [
  user("u1", "Fix the **login** page"),
  turn("t1", ["Looking at it.", "The login page now works."]),
  user("u2", "> quoted line\n\nKeep going"),
  turn("t2", ["All 181 browser tests are green."]),
  user("u3", "run it", { origin: "control" }),
  user("u4", "Ship it"),
];

afterEach(cleanup);

describe("promptMarks", () => {
  it("lists every typed message with the last prose of its answer", () => {
    expect(promptMarks(ITEMS)).toEqual([
      { id: "u1", index: 0, prompt: "Fix the login page", reply: "The login page now works." },
      { id: "u2", index: 2, prompt: "Keep going", reply: "All 181 browser tests are green." },
      { id: "u4", index: 5, prompt: "Ship it", reply: "" },
    ]);
  });

  it("skips steers and commentary in the answer and names files of an empty message", () => {
    const items: TimelineItem[] = [
      user("u1", "", { attachments: [{ name: "plan.pdf", kind: "pdf", describedBy: "extraction" }] }),
      turn("t1", [], {
        blocks: [
          { kind: "text", id: "a", text: "Final answer." },
          { kind: "text", id: "steer-1", text: "also do X" },
          { kind: "text", id: "b", text: "thinking aloud", phase: "commentary" },
        ],
      }),
    ];
    expect(promptMarks(items)).toEqual([{ id: "u1", index: 0, prompt: "plan.pdf", reply: "Final answer." }]);
  });
});

function Harness({ items, shownIds, revealIndex }: { items: TimelineItem[]; shownIds: string[]; revealIndex: (i: number) => void }) {
  const scroller = useRef<HTMLDivElement | null>(null);
  const pinned = useRef(true);
  return <div style={{ position: "relative" }}>
    <div ref={scroller} data-testid="scroller">
      {shownIds.map((id) => <div key={id} data-prompt-id={id}>{id}</div>)}
    </div>
    <ThreadPromptRail items={items} shown={shownIds} scroller={scroller} pinned={pinned} revealIndex={revealIndex} />
  </div>;
}

describe("ThreadPromptRail", () => {
  it("draws one line per typed message and shows the message with its answer on hover", () => {
    render(<Harness items={ITEMS} shownIds={["u1", "u2", "u4"]} revealIndex={vi.fn()} />);
    const ticks = screen.getAllByTestId("thread-prompt-tick");
    expect(ticks).toHaveLength(3);
    fireEvent.pointerEnter(ticks[1]);
    const card = screen.getByTestId("thread-prompt-card");
    expect(card.textContent).toContain("Keep going");
    expect(card.textContent).toContain("All 181 browser tests are green.");
  });

  it("stays away from a thread with a single message", () => {
    render(<Harness items={ITEMS.slice(0, 2)} shownIds={["u1"]} revealIndex={vi.fn()} />);
    expect(screen.queryByTestId("thread-prompt-rail")).toBeNull();
  });

  it("scrolls to a message on the page", () => {
    const scrollTo = vi.fn();
    const original = HTMLElement.prototype.scrollTo;
    HTMLElement.prototype.scrollTo = scrollTo as unknown as typeof HTMLElement.prototype.scrollTo;
    try {
      render(<Harness items={ITEMS} shownIds={["u1", "u2", "u4"]} revealIndex={vi.fn()} />);
      fireEvent.click(screen.getAllByTestId("thread-prompt-tick")[0]);
      expect(scrollTo).toHaveBeenCalledWith({ top: 0, behavior: "smooth" });
    } finally {
      HTMLElement.prototype.scrollTo = original;
    }
  });

  it("asks the timeline to reveal a windowed-out message, then lands on it", () => {
    const revealIndex = vi.fn();
    const { rerender } = render(<Harness items={ITEMS} shownIds={["u4"]} revealIndex={revealIndex} />);
    fireEvent.click(screen.getAllByTestId("thread-prompt-tick")[0]);
    expect(revealIndex).toHaveBeenCalledWith(0);
    const scroller = screen.getByTestId("scroller");
    scroller.scrollTop = 500;
    const rect = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      return { top: this.dataset.promptId === "u1" ? -300 : 0, height: 0 } as DOMRect;
    });
    try {
      act(() => { rerender(<Harness items={ITEMS} shownIds={["u1", "u2", "u4"]} revealIndex={revealIndex} />); });
      // 500 scrolled, the message 300 above the top, 16 of room kept above it.
      expect(scroller.scrollTop).toBe(184);
    } finally {
      rect.mockRestore();
    }
  });

  it("moves focus between lines with the arrow keys", () => {
    render(<Harness items={ITEMS} shownIds={["u1", "u2", "u4"]} revealIndex={vi.fn()} />);
    const ticks = screen.getAllByTestId("thread-prompt-tick");
    ticks[0].focus();
    fireEvent.keyDown(ticks[0], { key: "ArrowDown" });
    expect(document.activeElement).toBe(ticks[1]);
    fireEvent.keyDown(ticks[1], { key: "End" });
    expect(document.activeElement).toBe(ticks[2]);
  });
});
