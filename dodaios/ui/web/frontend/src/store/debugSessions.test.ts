import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { fakeDebugBackend, pausedSession } from "@/components/agentic/sidePanel/debug/debug.testkit";
import { useCodeEditorStore } from "@/store/codeEditor";
import { isDebuggablePath, pausedAt, useDebugStore } from "./debugSessions";

const KEY = "jarvis.agenticIde.debug.breakpoints.v1";
const lines = (workspaceId: string) => (useDebugStore.getState().breakpoints[workspaceId] ?? []).map((item) => `${item.path}:${item.line}`);

beforeEach(() => {
  localStorage.clear();
  useDebugStore.setState({ sessions: [], revision: -1, error: "", breakpoints: {} });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("breakpoints", () => {
  it("are set and removed by a click on the same line, sorted, and kept for the next start of the app", () => {
    const store = useDebugStore.getState();
    store.toggleBreakpoint("w", "b.py", 9);
    store.toggleBreakpoint("w", "a.py", 20);
    store.toggleBreakpoint("w", "a.py", 3);
    expect(lines("w")).toEqual(["a.py:3", "a.py:20", "b.py:9"]);
    expect(JSON.parse(localStorage.getItem(KEY) ?? "{}").w).toHaveLength(3);

    store.toggleBreakpoint("w", "a.py", 20);
    store.removeBreakpoint("w", "b.py", 9);
    expect(lines("w")).toEqual(["a.py:3"]);

    store.clearBreakpoints("w");
    expect(useDebugStore.getState().breakpoints).toEqual({});
    expect(localStorage.getItem(KEY)).toBe("{}");
  });

  it("follow their code when an edit moves the lines of one file", () => {
    const store = useDebugStore.getState();
    store.toggleBreakpoint("w", "a.py", 3);
    store.toggleBreakpoint("w", "a.py", 8);
    store.toggleBreakpoint("w", "b.py", 1);

    store.moveBreakpoints("w", "a.py", [5, 10]);
    expect(lines("w")).toEqual(["a.py:5", "a.py:10", "b.py:1"]);

    // Two breakpoints whose lines were joined by a deletion become one.
    store.moveBreakpoints("w", "a.py", [5, 5]);
    expect(lines("w")).toEqual(["a.py:5", "b.py:1"]);
  });

  it("reach a program that is already running", async () => {
    const live = pausedSession({ status: "running", pause: null });
    const backend = fakeDebugBackend({ "PUT /api/agentic-ide/debug/sessions/s1/breakpoints": live });
    vi.stubGlobal("fetch", backend.fetcher);
    useDebugStore.setState({ sessions: [live, pausedSession({ id: "old", status: "exited", pause: null })] });

    useDebugStore.getState().toggleBreakpoint("w", "blog.py", 4);
    await vi.waitFor(() => expect(backend.calls).toHaveLength(1));
    expect(backend.calls[0]).toEqual({
      key: "PUT /api/agentic-ide/debug/sessions/s1/breakpoints",
      body: { breakpoints: [{ path: "blog.py", line: 4, condition: "" }] },
    });
  });

  it("are offered in the files the debugger can run", () => {
    expect(["a.py", "src/b.mjs", "c.TS", "d.cjs"].every(isDebuggablePath)).toBe(true);
    expect(["a.pyc", "README.md", "style.css", "py"].some(isDebuggablePath)).toBe(false);
  });
});

describe("sessions", () => {
  it("start with the workspace's breakpoints and open the line a program pauses on, once", async () => {
    const paused = pausedSession();
    const backend = fakeDebugBackend({
      "POST /api/agentic-ide/debug/sessions": paused,
      "GET /api/agentic-ide/debug/sessions": { revision: 4, sessions: [pausedSession({ status: "exited", pause: null, exit_code: 1 })] },
    });
    vi.stubGlobal("fetch", backend.fetcher);
    const openFile = vi.spyOn(useCodeEditorStore.getState(), "openFile").mockImplementation(() => undefined);
    useDebugStore.getState().toggleBreakpoint("w", "blog.py", 11);

    await useDebugStore.getState().start({ workspaceId: "w", program: "blog.py", args: "x", module: false, runtime: "" });

    expect(backend.calls[0].body).toEqual({
      workspace_id: "w", program: "blog.py", args: "x", module: false, runtime: "",
      breakpoints: [{ path: "blog.py", line: 11, condition: "" }],
    });
    expect(pausedAt(paused)).toEqual({ path: "blog.py", line: 12 });
    expect(openFile).toHaveBeenCalledExactlyOnceWith("w", "blog.py", { line: 12, preview: false });

    // The program ended: the store follows it there and then stops asking.
    await vi.waitFor(() => expect(useDebugStore.getState().sessions[0].status).toBe("exited"));
    expect(useDebugStore.getState().revision).toBe(4);
    expect(pausedAt(useDebugStore.getState().sessions[0])).toBeNull();
  });
});
