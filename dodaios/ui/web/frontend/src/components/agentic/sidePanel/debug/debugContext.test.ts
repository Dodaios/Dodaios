import { afterEach, describe, expect, it, vi } from "vitest";

import { attachDebugContext, formatDebugContextForPrompt, useDebugContextStore, type DebugAttachment } from "./debugContext";
import { debugAttachmentTitle, pauseReasonLabel, scopeLabel, sessionStatusLabel } from "./debugLabels";
import { fakeDebugBackend, pausedSession } from "./debug.testkit";
import { translate } from "@/i18n";

const item = (text: string): Omit<DebugAttachment, "id" | "createdAt"> => ({
  sessionId: "s1",
  label: { program: "blog.py", kind: "session", reason: "exception" },
  text,
});

afterEach(() => {
  vi.unstubAllGlobals();
  useDebugContextStore.setState({ byTarget: {}, focusNonce: {} });
});

describe("staged debug data", () => {
  it("goes in front of what the person typed, block by block", () => {
    const store = useDebugContextStore.getState();
    const first = store.add("t1", item("[Debug Session]\nA"));
    store.add("t1", item("[Debug Session]\nB\n"));
    const staged = useDebugContextStore.getState().byTarget.t1;

    expect(formatDebugContextForPrompt(staged, "  Why does this fail?  ")).toBe(
      "[Debug Session]\nA\n\n[Debug Session]\nB\n\nWhy does this fail?",
    );
    expect(formatDebugContextForPrompt(staged, "")).toBe("[Debug Session]\nA\n\n[Debug Session]\nB");
    expect(formatDebugContextForPrompt([], " hello ")).toBe("hello");
    expect(first.id).not.toBe(staged[1].id);
  });

  it("is taken once for a send and comes back ahead of anything staged since", () => {
    const store = useDebugContextStore.getState();
    store.add("t1", item("one"));
    const taken = store.take("t1");
    expect(taken.map((entry) => entry.text)).toEqual(["one"]);
    expect(useDebugContextStore.getState().byTarget.t1).toBeUndefined();
    expect(store.take("t1")).toEqual([]);

    store.add("t1", item("two"));
    store.restore("t1", taken);
    expect(useDebugContextStore.getState().byTarget.t1.map((entry) => entry.text)).toEqual(["one", "two"]);

    store.remove("t1", taken[0].id);
    store.remove("t1", useDebugContextStore.getState().byTarget.t1[0].id);
    expect("t1" in useDebugContextStore.getState().byTarget).toBe(false);
  });

  it("asks the backend for the text, stages it and calls the composer to the front", async () => {
    const context = { text: "[Debug Session]\nProgram: blog.py", label: { program: "blog.py", kind: "variable", reason: "exception", name: "post" } };
    const backend = fakeDebugBackend({ "POST /api/agentic-ide/debug/sessions/s1/context": context });
    vi.stubGlobal("fetch", backend.fetcher);

    const created = await attachDebugContext("t9", pausedSession(), { kind: "variable", frame: 0, scope: 0, name: "post" });

    expect(backend.calls[0].body).toEqual({ kind: "variable", frame: 0, scope: 0, name: "post" });
    expect(created.text).toBe(context.text);
    expect(useDebugContextStore.getState().byTarget.t9).toHaveLength(1);
    expect(useDebugContextStore.getState().focusNonce.t9).toBe(1);
  });

  it("stages nothing when the program has moved on", async () => {
    vi.stubGlobal("fetch", fakeDebugBackend({}).fetcher);
    await expect(attachDebugContext("t9", pausedSession(), { kind: "session" })).rejects.toThrow("no route");
    expect(useDebugContextStore.getState().byTarget.t9).toBeUndefined();
  });
});

describe("debug labels", () => {
  it("names a pause, a scope and a session's state in words", () => {
    expect(pauseReasonLabel("exception", translate)).toBe("Paused on an error");
    expect(pauseReasonLabel("something-new", translate)).toBe("Paused");
    expect(scopeLabel("closure", translate)).toBe("Closure");
    expect(scopeLabel("with", translate)).toBe("with");
    expect(sessionStatusLabel(pausedSession(), translate)).toBe("Paused on an error");
    expect(sessionStatusLabel(pausedSession({ status: "running", pause: null }), translate)).toBe("Running");
    expect(sessionStatusLabel(pausedSession({ status: "exited", pause: null, exit_code: 0 }), translate)).toBe("Ended");
    expect(sessionStatusLabel(pausedSession({ status: "exited", pause: null, exit_code: 3 }), translate)).toBe("Ended with code 3");
    expect(sessionStatusLabel(pausedSession({ status: "exited", pause: null, exit_code: 15, stopped: true }), translate)).toBe("Stopped");
  });

  it("titles each kind of attachment", () => {
    const base = { program: "blog.py", reason: "breakpoint" };
    expect(debugAttachmentTitle({ ...base, kind: "session" }, translate)).toBe("blog.py · Paused at a breakpoint");
    expect(debugAttachmentTitle({ ...base, kind: "scope", scope: "local", name: "matches" }, translate)).toBe("blog.py · Local: matches");
    expect(debugAttachmentTitle({ ...base, kind: "variable", name: "post" }, translate)).toBe("blog.py · post");
    expect(debugAttachmentTitle({ ...base, kind: "expression", name: "len(posts)" }, translate)).toBe("blog.py · len(posts)");
  });
});
