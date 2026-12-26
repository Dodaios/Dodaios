/**
 * Switching between workspaces with real panes in them.
 *
 * The unit tests beside this one mock the grid; these mount the whole tree —
 * retained grids, their panes, xterm's place in them — and count what a
 * switch costs: terminals built, sockets opened, replays parsed, GPU contexts
 * created. Going back to a workspace that was just on screen used to cost all
 * of them again for any workspace of eight panes or more.
 */
import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { SessionState } from "@/lib/agenticIdeApi";

const harness = vi.hoisted(() => ({
  terminals: [] as Array<{ host: HTMLElement | null; addons: unknown[]; resets: number; disposed: boolean }>,
  webgl: [] as Array<{ disposed: boolean }>,
  sockets: 0,
  /** Milliseconds of main thread one terminal construction costs. */
  buildCost: 0,
  clock: 0,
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
    record = { host: null as HTMLElement | null, addons: [] as unknown[], resets: 0, disposed: false };
    constructor() {
      harness.terminals.push(this.record);
      harness.clock += harness.buildCost;
    }
    loadAddon(addon: unknown) { this.record.addons.push(addon); }
    open(host: HTMLElement) { this.record.host = host; }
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
    write(_text: string, callback?: () => void) { callback?.(); }
    scrollToBottom() {}
    scrollToLine() {}
    reset() { this.record.resets += 1; }
    resize() {}
    refresh() {}
    clearTextureAtlas() {}
    dispose() { this.record.disposed = true; }
  },
}));
vi.mock("@xterm/addon-fit", () => ({ FitAddon: class { fit() {} proposeDimensions() { return { cols: 80, rows: 24 }; } } }));
vi.mock("@xterm/addon-web-links", () => ({ WebLinksAddon: class {} }));
vi.mock("@xterm/addon-unicode11", () => ({ Unicode11Addon: class {} }));
vi.mock("@xterm/addon-canvas", () => ({ CanvasAddon: class { dispose() {} } }));
vi.mock("@xterm/addon-webgl", () => ({
  WebglAddon: class {
    disposed = false;
    constructor() { harness.webgl.push(this); }
    activate() {}
    dispose() { this.disposed = true; }
    onContextLoss() { return { dispose() {} }; }
    onRemoveTextureAtlasCanvas() { return { dispose() {} }; }
  },
}));
vi.mock("./paneSocket", () => ({
  openPaneSocket: (_options: unknown, handlers: { onReplay: (text: string) => void }) => {
    harness.sockets += 1;
    // The server re-draws a joining pane from its replay buffer.
    queueMicrotask(() => handlers.onReplay("\x1b[2Jthe agent's screen"));
    return { send: () => true, close() {} };
  },
}));
vi.mock("./paneFileDrag", () => ({ usePaneFileDrag: () => ({ dragging: false, handlers: {} }) }));
vi.mock("@/lib/editActions", () => ({ attachTerminalBridge: () => undefined }));
vi.mock("@/hooks/useComputers", () => ({ useComputerChoices: () => [] }));
vi.mock("@/hooks/useTheme", () => ({ useThemeValue: () => "dark" }));
vi.mock("@/lib/agenticIdeApi", () => ({ attachToTerminal: vi.fn(), moveTerminal: vi.fn(), renameTerminal: vi.fn(), saveLayoutWeights: vi.fn() }));

import { RetainedWorkspaceGrid } from "./RetainedWorkspaceGrid";
import { balancedLayout } from "./workspaceDocking";
import { MAX_WEBGL_PANES, resetWebglPaneCount } from "./terminalRenderer";
import { pendingPaneSetups } from "./paneSetupQueue";

const session = (id: string, count: number) => {
  const names = Array.from({ length: count }, (_, index) => `${id}${index}`);
  return {
    id, name: id, folder: "/code", layout: balancedLayout(names),
    terminals: names.map((name) => ({ name, key: name, history_id: name, display_name: "Agent", agent: "agent" })),
  } as unknown as SessionState;
};
const props = {
  onChanged: vi.fn(), onAdd: vi.fn(), onClose: vi.fn(), onSelect: vi.fn(),
  selected: "", fontSize: 15, appearance: "dark" as const, onScreen: true,
};

/** Let queued pane builds, replays and renderer hand-overs run to the end. */
async function settle() {
  for (let task = 0; task < 40; task += 1) {
    await act(async () => {
      await new Promise<void>((resolve) => setImmediate(resolve));
    });
    if (pendingPaneSetups() === 0 && task > 2) break;
  }
}

const totals = () => ({
  terminals: harness.terminals.length,
  sockets: harness.sockets,
  replays: harness.terminals.reduce((sum, terminal) => sum + terminal.resets, 0),
});

/** Does the pane drawn in `host` draw with a live WebGL context? */
function drawsWithWebgl(name: string): boolean {
  const record = harness.terminals.find((terminal) =>
    !terminal.disposed && terminal.host?.dataset.testid === `agentic-terminal-host-${name}`);
  return Boolean(record?.addons.some((addon) => harness.webgl.includes(addon as { disposed: boolean })
    && !(addon as { disposed: boolean }).disposed));
}

class ResizeObserverStub { observe() {} unobserve() {} disconnect() {} }
class IntersectionObserverStub {
  observe() {} unobserve() {} disconnect() {}
  takeRecords() { return []; }
  root = null; rootMargin = ""; thresholds = [];
}

describe("switching between retained workspaces", () => {
  beforeEach(() => {
    harness.terminals = [];
    harness.webgl = [];
    harness.sockets = 0;
    harness.buildCost = 0;
    harness.clock = 0;
    resetWebglPaneCount();
    vi.stubGlobal("ResizeObserver", ResizeObserverStub);
    vi.stubGlobal("IntersectionObserver", IntersectionObserverStub);
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(800);
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(500);
  });
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("goes back to an eight-pane workspace without rebuilding, reconnecting or replaying anything", async () => {
    const workspaces = { A: session("A", 8), B: session("B", 8), C: session("C", 8) };
    const ids = Object.keys(workspaces);
    const view = render(<RetainedWorkspaceGrid {...props} session={workspaces.A} workspaceIds={ids} />);
    await settle();
    for (const id of ["B", "C"] as const) {
      view.rerender(<RetainedWorkspaceGrid {...props} session={workspaces[id]} workspaceIds={ids} />);
      await settle();
    }
    const opened = totals();
    expect(opened).toEqual({ terminals: 24, sockets: 24, replays: 24 });

    for (const id of ["A", "B", "C", "A"] as const) {
      view.rerender(<RetainedWorkspaceGrid {...props} session={workspaces[id]} workspaceIds={ids} />);
      await settle();
      expect(totals()).toEqual(opened);
      // The workspace on screen draws with WebGL, whatever the hidden ones
      // held: a parked pane gives its context to a pane being looked at.
      expect(workspaces[id].terminals.every((terminal) => drawsWithWebgl(terminal.name))).toBe(true);
    }
    expect(harness.webgl.filter((addon) => !addon.disposed)).toHaveLength(MAX_WEBGL_PANES);
  });

  it("builds a fresh sixteen-pane grid a pane per slice instead of in one task", async () => {
    vi.spyOn(performance, "now").mockImplementation(() => harness.clock);
    // Each build costs more than a whole slice of the main thread.
    harness.buildCost = 20;
    render(<RetainedWorkspaceGrid {...props} session={session("A", 16)} workspaceIds={["A"]} />);
    expect(harness.terminals).toHaveLength(1);
    expect(pendingPaneSetups()).toBe(15);
    await settle();
    expect(harness.terminals).toHaveLength(16);
    expect(harness.sockets).toBe(16);
  });
});
