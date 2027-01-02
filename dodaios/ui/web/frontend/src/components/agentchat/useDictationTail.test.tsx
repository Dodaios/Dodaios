import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useRef, useState } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { useEventStore } from "@/store/events";
import { ComposerChipField, type ComposerChipFieldHandle } from "./ComposerChipField";
import { useComposerDictation } from "./useComposerDictation";

vi.mock("@/hooks/useWebSocket", () => ({ getWSClient: () => ({ send: () => true }) }));

function Prompt({ chips = false }: { chips?: boolean }) {
  const [value, setValue] = useState("Draft");
  const input = useRef<HTMLTextAreaElement>(null);
  const field = useRef<ComposerChipFieldHandle>(null);
  const mirror = useRef<HTMLDivElement>(null);
  const mic = useComposerDictation((next) => {
    const text = typeof next === "function" ? next(value) : next;
    setValue(text);
    field.current?.setText(text);
  }, undefined, { ref: chips ? field : input, value, mirror });

  return <div data-testid="outer">
    {chips ? <ComposerChipField ref={field} placeholder="Message" onSubmit={() => {}} onDraftChange={() => {}} />
      : <textarea ref={input} value={value} onChange={(event) => setValue(event.target.value)} />}
    <div ref={mirror} data-testid="mirror">{value}</div>
    <button onClick={mic.toggle}>Microphone</button>
    <button onClick={mic.cancel}>Cancel</button>
  </div>;
}

function start(chips = false) {
  const view = render(<Prompt chips={chips} />);
  const box = screen.getByRole("textbox");
  const mic = screen.getByText("Microphone");
  const mirror = screen.getByTestId("mirror");
  const height = vi.fn(() => mirror.textContent!.length * 2);
  Object.defineProperties(box, { clientHeight: { value: 100 }, scrollHeight: { get: height } });
  mic.focus();
  fireEvent.click(mic);
  return { view, box, mic, mirror, height };
}

function update(words: string) {
  act(() => useEventStore.getState().updateDictationLive("", words));
}

function frame() {
  act(() => vi.advanceTimersToNextFrame());
}

beforeEach(() => {
  vi.useFakeTimers();
  useEventStore.getState().resetDictation();
});

afterEach(() => {
  cleanup();
  useEventStore.getState().resetDictation();
  vi.useRealTimers();
});

it.each([false, true])("shows the latest words for 48 seconds without moving focus or the page (chips=%s)", (chips) => {
  const { box, mic, mirror } = start(chips);
  const outer = screen.getByTestId("outer");
  outer.scrollTop = 57;
  for (let second = 1; second <= 48; second++) {
    update("three more words ".repeat(second));
    act(() => vi.advanceTimersByTime(1000));
    const expected = Math.max(0, box.scrollHeight - box.clientHeight);
    expect(box.scrollTop).toBe(expected);
    expect(mirror.scrollTop).toBe(expected);
    expect(outer.scrollTop).toBe(57);
    expect(document.activeElement).toBe(mic);
  }
  fireEvent.click(mic);
  act(() => useEventStore.getState().finishDictation("polished words ".repeat(80), "text"));
  frame();
  expect(box.scrollTop).toBe(box.scrollHeight - box.clientHeight);
  expect(mirror.scrollTop).toBe(box.scrollTop);
});

it("respects a reader scrolling up and resumes only when they return to the bottom", () => {
  const { box } = start();
  update("many words ".repeat(20));
  frame();
  // Scroll manually before the browser delivers the programmatic scroll event.
  box.scrollTop = 11;
  fireEvent.scroll(box);
  update("many words ".repeat(25));
  frame();
  expect(box.scrollTop).toBe(11);
  box.scrollTop = box.scrollHeight - box.clientHeight;
  fireEvent.scroll(box);
  update("many words ".repeat(30));
  frame();
  expect(box.scrollTop).toBe(box.scrollHeight - box.clientHeight);
});

it("preserves an upward movement before its scroll event reaches the pending frame", () => {
  const { box } = start();
  update("many words ".repeat(20));
  frame();
  update("many words ".repeat(25));
  box.scrollTop = 12;
  frame();
  expect(box.scrollTop).toBe(12);
  fireEvent.scroll(box);
  box.scrollTop = box.scrollHeight - box.clientHeight;
  fireEvent.scroll(box);
  update("many words ".repeat(30));
  frame();
  expect(box.scrollTop).toBe(box.scrollHeight - box.clientHeight);
});

it("coalesces revisions in one paint and skips pending work on cancel or unmount", () => {
  const { box, mic, view, height } = start();
  for (let i = 0; i < 10; i++) update("revision ".repeat(i + 1));
  expect(height).not.toHaveBeenCalled();
  frame();
  expect(height).toHaveBeenCalledTimes(1);
  update("a cancelled revision");
  fireEvent.click(screen.getByText("Cancel"));
  frame();
  expect(height).toHaveBeenCalledTimes(1);
  expect((box as HTMLTextAreaElement).value).toBe("Draft");
  fireEvent.click(mic);
  update("one more revision");
  view.unmount();
  frame();
  expect(height).toHaveBeenCalledTimes(1);
});

it("leaves ordinary typing and selection outside a dictation alone", () => {
  render(<Prompt />);
  const input = screen.getByRole("textbox") as HTMLTextAreaElement;
  fireEvent.change(input, { target: { value: "manual ".repeat(100) } });
  input.setSelectionRange(3, 10);
  input.scrollTop = 37;
  frame();
  expect(input.scrollTop).toBe(37);
  expect([input.selectionStart, input.selectionEnd]).toEqual([3, 10]);
});
