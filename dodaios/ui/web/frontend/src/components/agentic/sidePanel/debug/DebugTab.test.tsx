import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SIDE_PANEL_TAB_IDS } from "@/store/ideSidePanel";
import { useCodeEditorStore } from "@/store/codeEditor";
import { useDebugStore } from "@/store/debugSessions";
import { useIdeChatStore } from "@/store/ideChat";
import { SIDE_PANEL_TABS } from "../sidePanelTabs";
import { useDebugContextStore } from "./debugContext";
import { DebugTab } from "./DebugTab";
import { fakeDebugBackend, pausedSession } from "./debug.testkit";

vi.mock("../browser/browserAnnotations", async (original) => ({
  ...(await original<typeof import("../browser/browserAnnotations")>()),
  resolveActiveComposerTarget: () => "thread-1",
}));

const SESSIONS = "/api/agentic-ide/debug/sessions";

function serve(routes: Record<string, unknown>) {
  const backend = fakeDebugBackend(routes);
  vi.stubGlobal("fetch", backend.fetcher);
  return backend;
}

beforeEach(() => {
  localStorage.clear();
  useIdeChatStore.setState({ workspace: { id: "w", name: "Blog", path: "/blog" } });
  useDebugStore.setState({ sessions: [], revision: -1, error: "", breakpoints: {} });
  vi.spyOn(useCodeEditorStore.getState(), "openFile").mockImplementation(() => undefined);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  useIdeChatStore.setState({ workspace: null });
  useDebugContextStore.setState({ byTarget: {}, focusNonce: {} });
});

describe("DebugTab", () => {
  it("is a side-panel tab with its own letter", () => {
    const tab = SIDE_PANEL_TABS.find((item) => item.id === "debug");
    expect(tab?.shortcut).toBe("D");
    expect(SIDE_PANEL_TAB_IDS).toContain("debug");
    expect(SIDE_PANEL_TABS.filter((item) => item.shortcut === "D")).toHaveLength(1);
  });

  it("explains itself while nothing runs and starts the file the editor shows", async () => {
    const backend = serve({ [`GET ${SESSIONS}`]: { revision: 0, sessions: [] }, [`POST ${SESSIONS}`]: pausedSession() });
    useCodeEditorStore.setState({
      tabs: [{ key: "k", fileKey: "f", workspaceId: "w", path: "src/blog.py", mode: "edit", preview: false, group: 0 }],
      active: { w: "k" },
    });
    render(<DebugTab />);

    expect(screen.getByTestId("debug-empty").textContent).toContain("Open a Python or Node.js file");
    expect(screen.getByTestId("debug-start").textContent).toBe("Debug blog.py");

    fireEvent.click(screen.getByTestId("debug-options"));
    fireEvent.change(screen.getByTestId("debug-args"), { target: { value: "--fast" } });
    fireEvent.click(screen.getByTestId("debug-start"));

    await waitFor(() => expect(screen.getByTestId("debug-status").textContent).toBe("Paused on an error"));
    const started = backend.calls.find((call) => call.key === `POST ${SESSIONS}`);
    expect(started?.body).toMatchObject({ workspace_id: "w", program: "src/blog.py", args: "--fast", module: false });
    useCodeEditorStore.setState({ tabs: [], active: {} });
  });

  it("shows a paused program: the error, the stack, the variables and the output", async () => {
    serve({
      [`GET ${SESSIONS}`]: { revision: 3, sessions: [pausedSession()] },
      [`POST ${SESSIONS}/s1/expand`]: { variables: [{ name: "location", type: "NoneType", value: "None", kind: "data", ref: 0 }] },
      [`POST ${SESSIONS}/s1/evaluate`]: { variable: { name: "post.title", type: "str", value: "'Packing light'", kind: "data", ref: 0 } },
    });
    render(<DebugTab />);

    expect((await screen.findByTestId("debug-exception")).textContent).toBe("AttributeError: 'NoneType' object has no attribute 'lower'");
    expect(screen.getAllByTestId("debug-frame").map((row) => row.textContent)).toEqual(["matchesblog.py:12", "<module>blog.py:21"]);
    expect(screen.getAllByTestId("debug-variable").map((row) => row.getAttribute("data-name"))).toEqual(["post", "query", "helper"]);
    expect(screen.getByTestId("debug-output").textContent).toContain("args []");
    expect(screen.getByTestId("debug-breakpoints").textContent).toContain("No");

    fireEvent.click(screen.getByRole("button", { name: "Show what is inside post" }));
    expect(await screen.findByText("None")).toBeTruthy();

    fireEvent.change(screen.getByTestId("debug-expression"), { target: { value: "post.title" } });
    fireEvent.click(screen.getByRole("button", { name: "Evaluate" }));
    expect((await screen.findByTestId("debug-expression-result")).textContent).toContain("'Packing light'");

    // The outer frame has no variables of its own.
    fireEvent.click(screen.getAllByTestId("debug-frame")[1]);
    expect(within(screen.getByTestId("debug-variables")).getByText("No variables here.")).toBeTruthy();
    expect(useCodeEditorStore.getState().openFile).toHaveBeenLastCalledWith("w", "blog.py", { line: 21, preview: false });
  });

  it("steers the program and gives its state to the open thread", async () => {
    const context = { text: "[Debug Session]\nProgram: blog.py", label: { program: "blog.py", kind: "session", reason: "exception" } };
    const running = pausedSession({ status: "running", pause: null });
    const routes: Record<string, unknown> = {
      [`GET ${SESSIONS}`]: { revision: 3, sessions: [pausedSession()] },
      [`POST ${SESSIONS}/s1/context`]: context,
      [`POST ${SESSIONS}/s1/resume`]: running,
    };
    const backend = serve(routes);
    render(<DebugTab />);

    fireEvent.click(await screen.findByTestId("debug-attach"));
    fireEvent.click(screen.getByRole("menuitem", { name: /Whole session/ }));
    await waitFor(() => expect(screen.getByTestId("debug-note").textContent).toBe("Attached to the chat"));
    expect(useDebugContextStore.getState().byTarget["thread-1"][0].text).toBe(context.text);

    fireEvent.click(screen.getByRole("button", { name: "Attach query to chat" }));
    await waitFor(() => expect(useDebugContextStore.getState().byTarget["thread-1"]).toHaveLength(2));
    expect(backend.calls.filter((call) => call.key.endsWith("/context")).map((call) => call.body)).toEqual([
      { kind: "session" },
      { kind: "variable", frame: 0, scope: 0, name: "query" },
    ]);

    // From here on the server, too, says the program runs.
    routes[`GET ${SESSIONS}`] = { revision: 4, sessions: [running] };
    fireEvent.click(screen.getByRole("button", { name: "Step over" }));
    await waitFor(() => expect(screen.getByTestId("debug-status").textContent).toBe("Running"));
    expect(backend.calls.find((call) => call.key.endsWith("/resume"))?.body).toEqual({ action: "next" });
    expect((screen.getByTestId("debug-attach") as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Pause" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("lists the workspace's breakpoints and says what the server refused", async () => {
    serve({ [`GET ${SESSIONS}`]: { revision: 0, sessions: [] } });
    act(() => useDebugStore.getState().toggleBreakpoint("w", "src/blog.py", 7));
    useCodeEditorStore.setState({
      tabs: [{ key: "k", fileKey: "f", workspaceId: "w", path: "src/blog.py", mode: "edit", preview: false, group: 0 }],
      active: { w: "k" },
    });
    render(<DebugTab />);

    expect(screen.getByTestId("debug-breakpoint").textContent).toBe("blog.py:7");
    fireEvent.click(screen.getByTestId("debug-start"));
    expect((await screen.findByTestId("debug-problem")).textContent).toContain("no route");

    fireEvent.click(screen.getByRole("button", { name: "Remove all breakpoints" }));
    expect(screen.queryByTestId("debug-breakpoint")).toBeNull();
    useCodeEditorStore.setState({ tabs: [], active: {} });
  });
});
