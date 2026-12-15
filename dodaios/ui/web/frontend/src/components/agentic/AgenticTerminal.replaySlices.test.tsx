/**
 * A replay reaches xterm in slices, and is still one write to everything else.
 *
 * xterm parses each `write()` whole in the task it takes it in, so a pane
 * re-joining an agent with a long scrollback held the main thread for the
 * whole parse. These pin the two halves of the fix: the bytes arrive in
 * slices, unchanged and in order, and nothing that must not land mid-write —
 * a resize reflowing the buffer under a half-parsed screen — lands between
 * two of them.
 */
import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const harness = vi.hoisted(() => ({
  writes: [] as Array<{ text: string; done?: () => void }>,
  resets: 0,
  fits: 0,
  handlers: null as null | { onReplay: (text: string, awaitRepaint?: boolean) => void; onOutput: (text: string) => void },
}));

vi.mock("@xterm/xterm", () => ({
  Terminal: class {
    cols = 80;
    rows = 24;
    options: Record<string, unknown> = {};
    unicode = { activeVersion: "" };
    modes = { bracketedPasteMode: false };
    buffer = { active: { type: "normal", baseY: 0, viewportY: 0, cursorX: 0, cursorY: 0, getLine: () => undefined } };
    parser = {
      registerOscHandler: () => ({ dispose() {} }),
      registerCsiHandler: () => ({ dispose() {} }),
      registerEscHandler: () => ({ dispose() {} }),
    };
    loadAddon() {}
    open() {}
    focus() {}
    paste() {}
    input() {}
    attachCustomKeyEventHandler() {}
    attachCustomWheelEventHandler() {}
    getSelection() { return ""; }
    hasSelection() { return false; }
    getSelectionPosition() { return undefined; }
    onSelectionChange() { return { dispose() {} }; }
    onRender() { return { dispose() {} }; }
    onData() { return { dispose() {} }; }
    // Parsed later, as xterm does: the test decides when each write is done.
    write(text: string, done?: () => void) { harness.writes.push({ text, done }); }
    scrollToBottom() {}
    scrollToLine() {}
    reset() { harness.resets += 1; }
    resize() {}
    refresh() {}
    clearTextureAtlas() {}
    dispose() {}
  },
}));
vi.mock("@xterm/addon-fit", () => ({
  FitAddon: class {
    fit() { harness.fits += 1; }
    proposeDimensions() { return { cols: 80, rows: 24 }; }
  },
}));
vi.mock("@xterm/addon-web-links", () => ({ WebLinksAddon: class {} }));
vi.mock("@xterm/addon-unicode11", () => ({ Unicode11Addon: class {} }));
vi.mock("./terminalRenderer", () => ({
  attachTerminalRenderer: () => ({ kind: "webgl", park() {}, unpark() {}, dispose() {} }),
  clearTerminalTextureAtlas() {},
}));
vi.mock("./paneSocket", () => ({
  openPaneSocket: (_options: unknown, handlers: typeof harness.handlers) => {
    harness.handlers = handlers;
    return { send: () => true, close() {} };
  },
}));
vi.mock("./paneFileDrag", () => ({ usePaneFileDrag: () => ({ dragging: false, handlers: {} }) }));
vi.mock("@/lib/editActions", () => ({ attachTerminalBridge: () => undefined }));

import { AgenticTerminal } from "./AgenticTerminal";
import { WRITE_SLICE_CHARS } from "./terminal/connect/installPaneOutput";
import { RESIZE_PARSE_WAIT_MS } from "./terminal/paneShared";

/** Let xterm finish parsing everything handed to it so far. */
function parseAll() {
  act(() => {
    while (harness.writes.some((write) => write.done)) {
      const index = harness.writes.findIndex((write) => write.done);
      const [write] = harness.writes.splice(index, 1);
      write.done?.();
    }
  });
}

const pane = (maximized = false) => (
  <AgenticTerminal name="Dana" displayName="Agent" appearance="dark" fontSize={13} maximized={maximized} />
);

describe("replay slices", () => {
  beforeEach(() => {
    harness.writes = [];
    harness.resets = 0;
    harness.fits = 0;
    harness.handlers = null;
    vi.useFakeTimers();
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
    vi.spyOn(document, "hasFocus").mockReturnValue(false);
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(800);
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(500);
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("hands a long scrollback to xterm in slices, unchanged and in order", () => {
    render(pane());
    parseAll();
    harness.writes = [];
    // Ten thousand rows of history, the most a pane keeps.
    const replay = Array.from({ length: 10_000 }, (_, row) => `\x1b[32mrow ${row}\x1b[0m ✓ done`).join("\r\n");
    act(() => harness.handlers!.onReplay(replay));
    expect(harness.resets).toBe(1);
    // A slice small enough to parse well inside a frame.
    expect(WRITE_SLICE_CHARS).toBeLessThanOrEqual(64 * 1024);
    expect(harness.writes.length).toBeGreaterThan(1);
    expect(harness.writes.every((write) => write.text.length <= WRITE_SLICE_CHARS)).toBe(true);
    expect(harness.writes.map((write) => write.text).join("")).toBe(replay);
    // One callback, on the last slice: the reveal waits for the whole screen.
    expect(harness.writes.filter((write) => write.done)).toHaveLength(1);
    expect(harness.writes.at(-1)?.done).toBeDefined();
  });

  it("never cuts a surrogate pair in two", () => {
    render(pane());
    parseAll();
    harness.writes = [];
    const emoji = "🚀";
    const replay = "x".repeat(WRITE_SLICE_CHARS - 1) + emoji + "y".repeat(WRITE_SLICE_CHARS);
    act(() => harness.handlers!.onReplay(replay));
    expect(harness.writes[0].text.endsWith("x")).toBe(true);
    expect(harness.writes[1].text.startsWith(emoji)).toBe(true);
    expect(harness.writes.map((write) => write.text).join("")).toBe(replay);
  });

  it("leaves ordinary live output whole", () => {
    render(pane());
    parseAll();
    harness.writes = [];
    act(() => harness.handlers!.onOutput("a line of output\r\n"));
    expect(harness.writes.map((write) => write.text)).toEqual(["a line of output\r\n"]);
  });

  it("holds a resize until the last slice has parsed, however long that takes", () => {
    const view = render(pane());
    parseAll();
    act(() => harness.handlers!.onReplay("z".repeat(512 * 1024)));
    expect(harness.writes.length).toBeGreaterThan(1);
    const fitsBefore = harness.fits;
    // Maximizing refits at once, after a frame and twice more after that.
    view.rerender(pane(true));
    act(() => {
      vi.advanceTimersByTime(RESIZE_PARSE_WAIT_MS * 6);
    });
    expect(harness.fits).toBe(fitsBefore);
    parseAll();
    expect(harness.fits).toBeGreaterThan(fitsBefore);
  });
});
