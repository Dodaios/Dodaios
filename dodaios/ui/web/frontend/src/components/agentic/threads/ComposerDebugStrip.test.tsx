import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useDebugStore } from "@/store/debugSessions";
import { NO_DEBUG_ATTACHMENTS, useDebugContextStore } from "../sidePanel/debug/debugContext";
import { fakeDebugBackend, pausedSession } from "../sidePanel/debug/debug.testkit";
import { ComposerDebugAttach, ComposerDebugStrip } from "./ComposerDebugStrip";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  useDebugContextStore.setState({ byTarget: {}, focusNonce: {} });
  useDebugStore.setState({ sessions: [], revision: -1, error: "" });
});

function Strip({ threadKey }: { threadKey: string }) {
  const items = useDebugContextStore((state) => state.byTarget[threadKey] ?? NO_DEBUG_ATTACHMENTS);
  return <ComposerDebugStrip threadKey={threadKey} items={items} />;
}

describe("ComposerDebugStrip", () => {
  it("shows one pill per staged piece of debug data and removes it on request", () => {
    const store = useDebugContextStore.getState();
    store.add("t1", { sessionId: "s1", text: "a", label: { program: "blog.py", kind: "session", reason: "exception" } });
    store.add("t1", { sessionId: "s1", text: "b", label: { program: "blog.py", kind: "variable", reason: "exception", name: "post" } });
    render(<Strip threadKey="t1" />);

    const pills = screen.getAllByTestId("composer-debug-item");
    expect(pills.map((pill) => pill.textContent)).toEqual(["blog.py · Paused on an error", "blog.py · post"]);

    // A click on a pill shows the exact text the agent will receive; a second click hides it.
    expect(screen.queryByTestId("composer-debug-preview")).toBeNull();
    fireEvent.click(screen.getAllByTestId("composer-debug-show")[1]);
    expect(screen.getByTestId("composer-debug-preview").textContent).toBe("b");
    fireEvent.click(screen.getAllByTestId("composer-debug-show")[0]);
    expect(screen.getByTestId("composer-debug-preview").textContent).toBe("a");
    fireEvent.click(screen.getAllByTestId("composer-debug-show")[0]);
    expect(screen.queryByTestId("composer-debug-preview")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Remove blog.py · post" }));
    expect(screen.getAllByTestId("composer-debug-item")).toHaveLength(1);
    fireEvent.click(screen.getByTestId("composer-debug-remove"));
    expect(screen.queryByTestId("composer-debug-context")).toBeNull();
  });
});

describe("ComposerDebugAttach", () => {
  it("stays out of the composer until a program is paused", () => {
    render(<ComposerDebugAttach threadKey="t1" />);
    expect(screen.queryByTestId("composer-debug-attach")).toBeNull();

    act(() => useDebugStore.setState({ sessions: [pausedSession({ status: "running", pause: null })] }));
    expect(screen.queryByTestId("composer-debug-attach")).toBeNull();

    act(() => useDebugStore.setState({ sessions: [pausedSession()] }));
    expect(screen.getByRole("button", { name: "Attach a debug session" })).toBeTruthy();
  });

  it("offers the session, its scopes, its variables and an expression, and stages the pick", async () => {
    const context = { text: "[Debug Session]\nProgram: blog.py", label: { program: "blog.py", kind: "scope", reason: "exception", name: "matches", scope: "local" } };
    const backend = fakeDebugBackend({ "POST /api/agentic-ide/debug/sessions/s1/context": context });
    vi.stubGlobal("fetch", backend.fetcher);
    useDebugStore.setState({ sessions: [pausedSession()] });
    render(<><ComposerDebugAttach threadKey="t1" /><Strip threadKey="t1" /></>);

    fireEvent.click(screen.getByTestId("composer-debug-attach"));
    const rows = screen.getAllByRole("menuitem").map((row) => row.textContent);
    expect(rows).toEqual([
      "Whole sessionStack, variables, output",
      "Expression value…",
      "All variables in Local: matches",
      "post<Post object>",
      "query'Japan'",
    ]);
    expect(screen.getByText("blog.py · Paused on an error")).toBeTruthy();

    fireEvent.click(screen.getByRole("menuitem", { name: "All variables in Local: matches" }));
    await waitFor(() => expect(screen.getByTestId("composer-debug-item").textContent).toBe("blog.py · Local: matches"));
    expect(backend.calls[0].body).toEqual({ kind: "scope", frame: 0, scope: 0 });
    expect(screen.queryByTestId("debug-attach-menu")).toBeNull();
    expect(useDebugContextStore.getState().byTarget.t1[0].text).toBe(context.text);
  });

  it("takes a typed expression and says why when the program no longer answers", async () => {
    vi.stubGlobal("fetch", fakeDebugBackend({}).fetcher);
    useDebugStore.setState({ sessions: [pausedSession()] });
    render(<ComposerDebugAttach threadKey="t1" />);

    fireEvent.click(screen.getByTestId("composer-debug-attach"));
    fireEvent.click(screen.getByRole("menuitem", { name: "Expression value…" }));
    const field = screen.getByTestId("debug-attach-expression");
    fireEvent.change(field, { target: { value: " post.title " } });
    fireEvent.submit(field.closest("form")!);

    expect((await screen.findByRole("alert")).textContent).toContain("no route");
    expect(screen.getByTestId("debug-attach-menu")).toBeTruthy();
    expect(useDebugContextStore.getState().byTarget.t1).toBeUndefined();
  });
});
