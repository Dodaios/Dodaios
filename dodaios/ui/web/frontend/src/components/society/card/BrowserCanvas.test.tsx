import { createRef } from "react";
import { cleanup, fireEvent, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { BrowserCanvas, WHEEL_BATCH_MS } from "./BrowserCanvas";
import type { BrowserViewState } from "./useBrowserView";

const state: BrowserViewState = {
  connected: true, ready: true, fullWindow: false, extendedInput: true, previewPaused: false,
  loginAvailable: false, loginMode: false, loginReady: false, manual: true, running: false,
  controlPending: false, url: "https://example.org/", tabs: [], target: "", error: "",
};

function mount(control = vi.fn(), scrollOnHover = false) {
  const ref = createRef<HTMLCanvasElement>();
  const view = render(
    <BrowserCanvas canvas={ref} state={state} control={control} live ariaLabel="Page" scrollOnHover={scrollOnHover} />,
  );
  const canvas = ref.current as HTMLCanvasElement;
  vi.spyOn(canvas, "getBoundingClientRect").mockReturnValue({ left: 0, top: 0, width: 1280, height: 800 } as DOMRect);
  return { canvas, control, view };
}

const scrolls = (control: ReturnType<typeof vi.fn>) => control.mock.calls.filter(([op]) => op === "scroll");

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("BrowserCanvas wheel", () => {
  it("sends the first wheel event at once and sums what follows into one message", () => {
    const { canvas, control } = mount();
    canvas.focus();
    fireEvent.wheel(canvas, { clientX: 100, clientY: 200, deltaY: 12 });
    expect(scrolls(control)).toEqual([["scroll", { x: 100, y: 200, dx: 0, dy: 12 }]]);
    // A trackpad fires several events inside one batch time.
    for (const y of [210, 220, 230, 240]) fireEvent.wheel(canvas, { clientX: 100, clientY: y, deltaX: 1, deltaY: 10 });
    expect(scrolls(control)).toHaveLength(1);
    vi.advanceTimersByTime(WHEEL_BATCH_MS);
    expect(scrolls(control)).toHaveLength(2);
    // The whole distance, at the place of the newest event.
    expect(scrolls(control)[1]).toEqual(["scroll", { x: 100, y: 240, dx: 4, dy: 40 }]);
    vi.advanceTimersByTime(WHEEL_BATCH_MS * 4);
    expect(scrolls(control)).toHaveLength(2);
  });

  it("keeps one message inside what the server accepts", () => {
    const { canvas, control } = mount();
    canvas.focus();
    fireEvent.wheel(canvas, { clientX: 5, clientY: 5, deltaY: 1 });
    for (let n = 0; n < 3; n++) fireEvent.wheel(canvas, { clientX: 5, clientY: 5, deltaY: -9000 });
    vi.advanceTimersByTime(WHEEL_BATCH_MS);
    expect(scrolls(control)[1]).toEqual(["scroll", { x: 5, y: 5, dx: 0, dy: -10000 }]);
  });

  it("needs a click on the page first where the view is only a preview", () => {
    const { canvas, control } = mount();
    fireEvent.wheel(canvas, { clientX: 100, clientY: 200, deltaY: 12 });
    vi.advanceTimersByTime(WHEEL_BATCH_MS);
    expect(scrolls(control)).toEqual([]);
  });

  it("scrolls the page under the pointer where the view is a browser", () => {
    const { canvas, control } = mount(vi.fn(), true);
    expect(document.activeElement).not.toBe(canvas);
    fireEvent.wheel(canvas, { clientX: 100, clientY: 200, deltaY: 12 });
    expect(scrolls(control)).toEqual([["scroll", { x: 100, y: 200, dx: 0, dy: 12 }]]);
  });

  it("sends nothing after the view is gone", () => {
    const { canvas, control, view } = mount();
    canvas.focus();
    fireEvent.wheel(canvas, { clientX: 1, clientY: 1, deltaY: 5 });
    fireEvent.wheel(canvas, { clientX: 1, clientY: 1, deltaY: 5 });
    view.unmount();
    vi.advanceTimersByTime(WHEEL_BATCH_MS * 4);
    expect(scrolls(control)).toHaveLength(1);
  });
});

describe("BrowserCanvas drag text selection, copy, and HiDPI mapping", () => {
  it("dispatches pointer_down, pointer_move, pointer_up and suppresses duplicate click", () => {
    const { canvas, control } = mount();
    fireEvent.mouseDown(canvas, { clientX: 100, clientY: 120, button: 0, detail: 1 });
    vi.advanceTimersByTime(20);
    fireEvent.mouseMove(canvas, { clientX: 240, clientY: 120, buttons: 1 });
    fireEvent.mouseUp(canvas, { clientX: 240, clientY: 120, button: 0, detail: 1 });
    fireEvent.click(canvas, { clientX: 240, clientY: 120, button: 0, detail: 1 });

    expect(control.mock.calls).toEqual([
      ["pointer_down", { x: 100, y: 120, button: "left" }],
      ["pointer_move", { x: 240, y: 120, button: "left" }],
      ["pointer_up", { x: 240, y: 120, button: "left" }],
    ]);
  });

  it("maps HiDPI 2x canvas pixels back into logical CSS viewport coordinates", () => {
    const { canvas, control } = mount();
    canvas.width = 2560;
    canvas.height = 1600;
    canvas.dataset.browserCssWidth = "1280";
    canvas.dataset.browserCssHeight = "800";

    fireEvent.mouseDown(canvas, { clientX: 320, clientY: 200, button: 0, detail: 1 });
    fireEvent.mouseUp(canvas, { clientX: 320, clientY: 200, button: 0, detail: 1 });

    expect(control.mock.calls).toEqual([
      ["pointer_down", { x: 320, y: 200, button: "left" }],
      ["pointer_up", { x: 320, y: 200, button: "left" }],
    ]);
  });

  it("sends copy control on Ctrl+C", () => {
    const { canvas, control } = mount();
    canvas.focus();
    fireEvent.keyDown(canvas, { key: "c", ctrlKey: true });
    expect(control).toHaveBeenCalledWith("copy");
  });
});
