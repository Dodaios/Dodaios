import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { revealChatMessage } from "./revealChatMessage";

const centered = { block: "center", behavior: "smooth" };
const instant = { block: "center", behavior: "instant" };

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["requestAnimationFrame", "cancelAnimationFrame"] });
  vi.stubGlobal("matchMedia", () => ({ matches: false }));
});

afterEach(() => {
  document.body.replaceChildren();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

function conversation() {
  const root = document.createElement("section");
  root.className = "dodaios-chat-root";
  const viewport = document.createElement("div");
  viewport.setAttribute("data-radix-scroll-area-viewport", "");
  viewport.getBoundingClientRect = vi.fn(() => new DOMRect(0, 100, 400, 600));
  const column = document.createElement("div");
  column.className = "dodaios-chat-column";
  column.setAttribute("data-select-all", "");
  document.body.append(root);
  root.append(viewport);
  viewport.append(column);
  const message = () => {
    const row = document.createElement("p");
    row.scrollIntoView = vi.fn();
    row.getBoundingClientRect = vi.fn(() => new DOMRect(0, 500, 300, 40));
    column.append(row);
    return row;
  };
  return { column, viewport, message, finish: () => viewport.dispatchEvent(new Event("scrollend")) };
}

describe("revealChatMessage", () => {
  it("navigates immediately and corrects a layout shift only once after scrolling ends", () => {
    const { message, finish } = conversation();
    const row = message();
    row.getBoundingClientRect = vi.fn(() => new DOMRect(0, 380, 300, 40));
    revealChatMessage(row);
    expect(row.scrollIntoView).toHaveBeenCalledWith(centered);
    vi.advanceTimersToNextFrame();
    expect(row.getBoundingClientRect).not.toHaveBeenCalled();
    finish();
    // A row above the destination gains height before the next paint.
    row.getBoundingClientRect = vi.fn(() => new DOMRect(0, 510, 300, 40));
    vi.advanceTimersToNextFrame();
    expect(row.scrollIntoView).toHaveBeenNthCalledWith(2, instant);
    finish();
    vi.advanceTimersToNextFrame();
    expect(row.scrollIntoView).toHaveBeenCalledTimes(2);
  });

  it("does not scroll a second time for a centered row or a rounding difference", () => {
    const { message, finish } = conversation();
    const row = message();
    row.getBoundingClientRect = vi.fn(() => new DOMRect(0, 381, 300, 40));
    revealChatMessage(row);
    finish();
    vi.advanceTimersToNextFrame();
    expect(row.getBoundingClientRect).toHaveBeenCalledOnce();
    expect(row.scrollIntoView).toHaveBeenCalledTimes(1);
  });

  it.each(["wheel", "pointerdown", "touchstart", "keydown"])("yields to %s before the correction frame", (event) => {
    const { message, finish, viewport } = conversation();
    const row = message();
    revealChatMessage(row);
    finish();
    row.dispatchEvent(new Event(event, { bubbles: true }));
    vi.advanceTimersToNextFrame();
    expect(viewport.getBoundingClientRect).not.toHaveBeenCalled();
    expect(row.scrollIntoView).toHaveBeenCalledTimes(1);
  });

  it("lets a newer jump replace a queued correction in the same viewport", () => {
    const { message, finish } = conversation();
    const previous = message();
    const current = message();
    revealChatMessage(previous);
    finish();
    revealChatMessage(current);
    finish();
    vi.advanceTimersToNextFrame();
    expect(previous.scrollIntoView).toHaveBeenCalledTimes(1);
    expect(current.scrollIntoView).toHaveBeenNthCalledWith(2, instant);
  });

  it("leaves a removed destination alone without measuring it", () => {
    const { message, finish } = conversation();
    const row = message();
    revealChatMessage(row);
    finish();
    row.remove();
    vi.advanceTimersToNextFrame();
    expect(row.getBoundingClientRect).not.toHaveBeenCalled();
    expect(row.scrollIntoView).toHaveBeenCalledTimes(1);
  });

  it("settles an instant jump after layout when scrollend is unavailable", () => {
    const { message, viewport } = conversation();
    const row = message();
    const descriptor = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "onscrollend");
    try {
      Reflect.deleteProperty(HTMLElement.prototype, "onscrollend");
      expect("onscrollend" in viewport).toBe(false);
      revealChatMessage(row);
      expect(row.scrollIntoView).toHaveBeenNthCalledWith(1, instant);
      vi.advanceTimersToNextFrame();
      expect(row.scrollIntoView).toHaveBeenCalledTimes(1);
      vi.advanceTimersToNextFrame();
      expect(row.scrollIntoView).toHaveBeenNthCalledWith(2, instant);
    } finally {
      if (descriptor) Object.defineProperty(HTMLElement.prototype, "onscrollend", descriptor);
    }
  });

  it("reveals a notification in a mounting chat before the initial tail pin can steal the jump", () => {
    const row = conversation().message();
    revealChatMessage(row, "navigation");
    expect(row.scrollIntoView).toHaveBeenNthCalledWith(1, instant);
    vi.advanceTimersToNextFrame();
    vi.advanceTimersToNextFrame();
    expect(row.scrollIntoView).toHaveBeenNthCalledWith(2, instant);
  });

  it("respects reduced motion without waiting for a smooth scroll", () => {
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
    const row = conversation().message();
    revealChatMessage(row);
    expect(row.scrollIntoView).toHaveBeenNthCalledWith(1, instant);
    vi.advanceTimersToNextFrame();
    vi.advanceTimersToNextFrame();
    expect(row.scrollIntoView).toHaveBeenNthCalledWith(2, instant);
  });

  it("preserves native behavior on unrelated views without scheduling a correction", () => {
    const { column, message, finish } = conversation();
    column.removeAttribute("data-select-all");
    const row = message();
    revealChatMessage(row, "auto");
    finish();
    vi.advanceTimersToNextFrame();
    vi.advanceTimersToNextFrame();
    expect(row.scrollIntoView).toHaveBeenCalledExactlyOnceWith({ block: "center", behavior: "auto" });
    expect(row.getBoundingClientRect).not.toHaveBeenCalled();
  });
});
