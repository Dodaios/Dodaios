import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AgentChatEvent, AgentChatProvider, AgentChatSession } from "@/lib/agentChatApi";
import { EMPTY_TIMELINE } from "@/components/agentchat/reduce";
import { createAgentChatStore } from "@/store/agentChat";
import { ThreadComposer } from "./ThreadComposer";
import { SubagentDock } from "./ThreadSubagents";
import { listSubagents } from "./subagents";
import { useRecalledMessages } from "./recalledMessages";
import { ThreadChatContext } from "./threadModel";
import { useComposerQuotesStore } from "./threadQuotes";
import { LIVE_ANNOTATION_SCREENSHOT_NAME, useBrowserAnnotationsStore } from "../sidePanel/browser/browserAnnotations";
import { useDebugContextStore } from "../sidePanel/debug/debugContext";
import { clearSentPreviews, pendingPreviewFor } from "@/components/agentchat/sentPreviews";
import { restoreHeldFiles } from "@/components/agentchat/useChatAttachments";

const provider: AgentChatProvider = {
  id: "coding-seat", label: "Coding seat", family: "anthropic", agent: "claude", runner: "claude-cli",
  models_source: "curated", curated_models: [], default_model: "", keyless: true, native_resume: true,
  effort_levels: [], default_effort: "", permission_modes: [], default_permission_mode: "",
  cli_installed: true,
};

let nextThread = 0;

function mount({ existing = true, connected = true, prepareDraft = vi.fn(async () => "/worktree"), tray }: {
  existing?: boolean;
  connected?: boolean;
  prepareDraft?: () => Promise<string | null>;
  tray?: React.ReactNode;
} = {}) {
  const threadKey = `composer-${++nextThread}`;
  const store = createAgentChatStore("agent", "threads");
  const session: AgentChatSession = {
    session_id: threadKey, title: "Test thread", provider: provider.id, model: "", effort: "",
    cwd: "/project", permission_mode: "", surface: "agent", vendor_session: null,
    created_ms: 1, updated_ms: 1, message_count: 0, preview: "",
  };
  type ChatState = ReturnType<typeof store.getState>;
  const send = vi.fn<ChatState["send"]>()
    .mockResolvedValue("sent");
  const cancel = vi.fn().mockResolvedValue(undefined);
  const setDraft = vi.fn<ChatState["setDraft"]>(async (patch) => store.setState(({ draft }) => ({ draft: { ...draft, ...patch } })));
  const onSessionCreated = vi.fn();
  store.setState(({ draft }) => ({
    activeSessionId: existing ? threadKey : null,
    activeSession: existing ? session : null,
    catalog: { providers: [{ ...provider, cli_installed: connected }], default_cwd: "/project", shell: "bash" },
    draft: { ...draft, provider: provider.id, cwd: "/project", effort: "" },
    send, cancel, setDraft,
  }));

  const composer = (key = threadKey, onScreen = true, currentTray = tray) => (
    <ThreadChatContext.Provider value={store}>
      <ThreadComposer threadKey={key} prepareDraft={prepareDraft} onSessionCreated={onSessionCreated}
        autoFocusNonce={0} onScreen={onScreen} tray={currentTray} />
    </ThreadChatContext.Provider>
  );
  const view = render(composer());
  const box = screen.getByTestId("thread-composer-input") as HTMLTextAreaElement;
  const write = (value: string) => fireEvent.change(box, { target: { value } });
  const clickSend = () => fireEvent.click(screen.getByTestId("thread-send"));
  const show = (key?: string, onScreen?: boolean, currentTray?: React.ReactNode) =>
    view.rerender(composer(key, onScreen, currentTray === undefined ? tray : currentTray));
  return { store, session, send, cancel, setDraft, onSessionCreated, threadKey, box, write, clickSend, show };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail; });
  return { promise, resolve, reject };
}

afterEach(() => {
  cleanup();
  clearSentPreviews();
  vi.restoreAllMocks();
  useRecalledMessages.setState(useRecalledMessages.getInitialState());
  useComposerQuotesStore.setState({ byTarget: {}, focusNonce: {} });
  useDebugContextStore.setState({ byTarget: {}, focusNonce: {} });
  useBrowserAnnotationsStore.setState({
    byTarget: {},
    pendingScreenshots: {},
    removedScreenshots: {},
    focusNonce: {},
    sentNonce: 0,
  });
});

describe("ThreadComposer", () => {
  it.each(["separate", "together"])("keeps both same-name image drops through send (%s)", async (mode) => {
    const { box, clickSend, send } = mount({ existing: false });
    const shots = ["plan", "boat"].map((id) => ({
      name: "image.png", reference: "@.jarvis/drops/" + id + "-image.png", kind: "image",
      detail: "", described_by: "none", note: "",
    }));
    const upload = vi.spyOn(globalThis, "fetch");
    vi.spyOn(URL, "createObjectURL").mockReturnValueOnce("blob:plan").mockReturnValueOnce("blob:boat");
    const drop = async (items: typeof shots) => {
      upload.mockResolvedValueOnce(new Response(JSON.stringify({ cwd: "/project", attachments: items })));
      const files = items.map((item) => new File([item.reference], item.name, { type: "image/png" }));
      await act(async () => {
        fireEvent.drop(box, { dataTransfer: { files, types: ["Files"], getData: () => "" } });
      });
    };
    if (mode === "together") await drop(shots);
    else for (const shot of shots) await drop([shot]);

    const images = screen.getByTestId("chat-attachments").querySelectorAll("img");
    expect(Array.from(images, (img) => img.getAttribute("src"))).toEqual(["blob:plan", "blob:boat"]);
    if (mode === "together") fireEvent.click(screen.getAllByTestId("chat-attachment-remove-image.png")[0]);
    clickSend();
    await waitFor(() => expect(send).toHaveBeenCalledTimes(1));
    const sent = send.mock.calls[0][1] ?? [];
    expect(sent).toEqual(mode === "together" ? shots.slice(1) : shots);
    expect(sent.map(pendingPreviewFor)).toEqual(mode === "together" ? ["blob:boat"] : ["blob:plan", "blob:boat"]);
  });

  it("types without forcing layout when the browser sizes text fields", () => {
    vi.stubGlobal("CSS", { ...globalThis.CSS, supports: () => true });
    try {
      const { box, write } = mount();
      const height = vi.fn(() => 80);
      Object.defineProperty(box, "scrollHeight", { get: height });
      for (let n = 1; n <= 10; n++) write("a".repeat(n));
      expect(box.value).toBe("aaaaaaaaaa");
      expect(height).not.toHaveBeenCalled();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("sends trimmed text on Enter and leaves Shift+Enter and IME confirmation to the textarea", () => {
    const { box, write, send } = mount();
    write("   ");
    expect((screen.getByTestId("thread-send") as HTMLButtonElement).disabled).toBe(true);
    fireEvent.keyDown(box, { key: "Enter" });
    write("  First line\nSecond line  ");
    expect(fireEvent.keyDown(box, { key: "Enter", shiftKey: true })).toBe(true);
    expect(fireEvent.keyDown(box, { key: "Enter", isComposing: true })).toBe(true);
    expect(send).not.toHaveBeenCalled();

    expect(fireEvent.keyDown(box, { key: "Enter" })).toBe(false);
    expect(send).toHaveBeenCalledExactlyOnceWith("First line\nSecond line", [], [], expect.any(Function), undefined);
    expect(box.value).toBe("");
  });

  describe("with the agent's suggested next message", () => {
    const suggest = (store: ReturnType<typeof mount>["store"], more: Partial<typeof EMPTY_TIMELINE> = {}) =>
      act(() => store.setState({ timeline: { ...EMPTY_TIMELINE, promptSuggestion: "run the tests", ...more } }));

    it.each(["Tab", "ArrowRight"])("offers it greyed, takes it with %s unsent, and sends it on Enter", async (key) => {
      const { store, box, send } = mount();
      suggest(store);
      expect(screen.getByTestId("thread-suggestion").textContent).toContain("run the tests");
      expect(box.placeholder).toContain("run the tests");
      expect(box.value).toBe("");

      expect(fireEvent.keyDown(box, { key })).toBe(false);
      expect(box.value).toBe("run the tests");
      expect(screen.queryByTestId("thread-suggestion")).toBeNull();
      expect(send).not.toHaveBeenCalled();
      fireEvent.keyDown(box, { key: "Enter" });
      await waitFor(() => expect(send).toHaveBeenCalledOnce());
      expect(send.mock.calls[0][0]).toBe("run the tests");
    });

    it("hides while something is typed, and Escape gives Tab back to the page", () => {
      const { store, box, write } = mount();
      suggest(store);
      write("a");
      expect(screen.queryByTestId("thread-suggestion")).toBeNull();
      expect(fireEvent.keyDown(box, { key: "Tab" })).toBe(true);
      write("");
      expect(screen.queryByTestId("thread-suggestion")).not.toBeNull();
      expect(fireEvent.keyDown(box, { key: "Tab", shiftKey: true })).toBe(true);
      fireEvent.keyDown(box, { key: "Escape" });
      expect(screen.queryByTestId("thread-suggestion")).toBeNull();
      expect(fireEvent.keyDown(box, { key: "Tab" })).toBe(true);
      expect(box.value).toBe("");
    });

    it("is taken by its key hint, and not offered while the agent works", () => {
      const { store, box } = mount();
      suggest(store);
      fireEvent.click(screen.getByRole("button", { name: "Use the suggested message" }));
      expect(box.value).toBe("run the tests");
      fireEvent.change(box, { target: { value: "" } });
      act(() => store.setState({ busy: true }));
      expect(screen.queryByTestId("thread-suggestion")).toBeNull();
    });
  });

  it("keeps a separate unsent draft when switching threads", () => {
    const { box, write, show, threadKey } = mount();
    write("First draft");
    show(`${threadKey}-other`);
    expect(box.value).toBe("");
    write("Second draft");
    show();
    expect(box.value).toBe("First draft");
    show(`${threadKey}-other`);
    expect(box.value).toBe("Second draft");
  });

  it("prepares the working folder once before dispatch and forwards the created session", async () => {
    const preparation = deferred<string>();
    const prepareDraft = vi.fn(() => preparation.promise);
    const { session, store, send, setDraft, onSessionCreated, box, write, clickSend } =
      mount({ existing: false, prepareDraft });
    send.mockImplementation(async (_text, _files, _tools, created) => {
      expect(store.getState().draft.cwd).toBe("/worktree");
      created?.(session);
      return "sent";
    });

    write("Start here");
    clickSend();
    write("Next message");
    fireEvent.keyDown(box, { key: "Enter" });
    expect(prepareDraft).toHaveBeenCalledTimes(1);
    expect(send).not.toHaveBeenCalled();
    expect((screen.getByTestId("thread-send") as HTMLButtonElement).disabled).toBe(true);

    await act(async () => preparation.resolve("/worktree"));
    expect(setDraft).toHaveBeenCalledExactlyOnceWith({ cwd: "/worktree" });
    expect(send).toHaveBeenCalledExactlyOnceWith("Start here", [], [], expect.any(Function), undefined);
    expect(onSessionCreated).toHaveBeenCalledExactlyOnceWith(session);
    expect(box.value).toBe("Next message");
  });

  it("restores the draft when folder preparation is cancelled or fails", async () => {
    const prepareDraft = vi.fn<() => Promise<string | null>>()
      .mockResolvedValueOnce(null)
      .mockRejectedValueOnce(new Error("Cannot prepare folder"));
    const { send, box, write, clickSend } = mount({ existing: false, prepareDraft });

    write("Keep this draft");
    clickSend();
    await waitFor(() => expect(box.value).toBe("Keep this draft"));
    expect(screen.queryByRole("alert")).toBeNull();

    clickSend();
    expect((await screen.findByRole("alert")).textContent).toBe("Cannot prepare folder");
    expect(box.value).toBe("Keep this draft");
    expect(send).not.toHaveBeenCalled();
  });

  it("returns a pending first message to its own draft if another thread opens during preparation", async () => {
    const preparation = deferred<string>();
    const { store, threadKey, show, setDraft, send, box, write, clickSend } =
      mount({ existing: false, prepareDraft: () => preparation.promise });
    write("Start the new thread");
    clickSend();
    const openedThread = `${threadKey}-opened`;
    act(() => store.setState({ activeSessionId: openedThread }));
    show(openedThread);
    write("Leave this here");

    await act(async () => preparation.resolve("/worktree"));
    expect(setDraft).not.toHaveBeenCalled();
    expect(send).not.toHaveBeenCalled();
    expect(box.value).toBe("Leave this here");
    show(threadKey);
    expect(box.value).toBe("Start the new thread");
  });

  it("puts a failed send back ahead of text entered while it was pending", async () => {
    const delivery = deferred<"failed">();
    const { send, box, write, clickSend } = mount();
    send.mockReturnValueOnce(delivery.promise);

    write("Original message");
    clickSend();
    write("New draft");
    await act(async () => delivery.resolve("failed"));

    expect(box.value).toBe("Original message\nNew draft");
    expect((screen.getByTestId("thread-send") as HTMLButtonElement).disabled).toBe(false);
  });

  it("keeps a message for a disconnected agent but still dispatches /clear for an existing thread", () => {
    const { send, box, write, clickSend } = mount({ connected: false });

    write("Keep these words");
    clickSend();
    expect(screen.getByRole("alert").textContent).toBeTruthy();
    expect(box.value).toBe("Keep these words");
    expect(send).not.toHaveBeenCalled();

    write("/clear");
    clickSend();
    expect(send).toHaveBeenCalledExactlyOnceWith("/clear", [], [], expect.any(Function), undefined);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(box.value).toBe("");
  });

  it("stops a working turn when the composer has no follow-up", () => {
    const { store, cancel, send } = mount();
    act(() => store.getState().ingest({
      seq: 1, ts_ms: 1, kind: "turn_started", payload: { turn_id: "t1", provider: provider.id },
    } as AgentChatEvent));
    fireEvent.click(screen.getByTestId("thread-stop"));
    expect(cancel).toHaveBeenCalledExactlyOnceWith("thread-stop-button");
    expect(send).not.toHaveBeenCalled();
  });

  it("stays stoppable while the turn only waits on background tasks", () => {
    // A claude-cli turn answered and waits on shells: with nothing typed the
    // button was a disabled send arrow, leaving the turn impossible to stop.
    const { store, cancel, send } = mount();
    act(() => {
      store.getState().ingest({
        seq: 1, ts_ms: 1, kind: "turn_started", payload: { turn_id: "t1", provider: provider.id },
      } as AgentChatEvent);
      store.getState().ingest({
        seq: 2, ts_ms: 2, kind: "assistant_text", payload: { turn_id: "t1", message_id: "m1", text: "Tests run in the background." },
      } as AgentChatEvent);
      store.getState().ingest({
        seq: 3, ts_ms: 3, kind: "background_wait", payload: { turn_id: "t1", tasks: ["Run the full test suite"] },
      } as AgentChatEvent);
    });
    fireEvent.click(screen.getByTestId("thread-stop"));
    expect(cancel).toHaveBeenCalledExactlyOnceWith("thread-stop-button");
    expect(send).not.toHaveBeenCalled();
  });

  it("steers a waiting turn from the send arrow once text is typed", () => {
    const { store, cancel, send, write } = mount();
    act(() => {
      store.getState().ingest({
        seq: 1, ts_ms: 1, kind: "turn_started", payload: { turn_id: "t1", provider: provider.id },
      } as AgentChatEvent);
      store.getState().ingest({
        seq: 2, ts_ms: 2, kind: "assistant_text", payload: { turn_id: "t1", message_id: "m1", text: "Tests run in the background." },
      } as AgentChatEvent);
      store.getState().ingest({
        seq: 3, ts_ms: 3, kind: "background_wait", payload: { turn_id: "t1", tasks: ["Run the full test suite"] },
      } as AgentChatEvent);
    });
    write("Skip the rest");
    expect(screen.queryByTestId("thread-stop")).toBeNull();
    fireEvent.click(screen.getByTestId("thread-send"));
    expect(cancel).not.toHaveBeenCalled();
    expect(send).toHaveBeenCalledExactlyOnceWith("Skip the rest", [], [], expect.any(Function), undefined);
  });

  it("leaves Escape alone when hidden and recalls an unanswered send when shown", () => {
    const { store, threadKey, box, cancel, write, clickSend, show } = mount();
    write("Take this back");
    clickSend();
    act(() => store.getState().ingest({
      seq: 1, ts_ms: 1, kind: "user_message", payload: { text: "Take this back" },
    } as AgentChatEvent));

    show(undefined, false);
    expect(fireEvent.keyDown(window, { key: "Escape" })).toBe(true);
    expect(cancel).not.toHaveBeenCalled();
    expect(box.value).toBe("");

    show();
    expect(fireEvent.keyDown(window, { key: "Escape" })).toBe(false);
    expect(cancel).toHaveBeenCalledExactlyOnceWith("thread-recall");
    expect(useRecalledMessages.getState().bySession[threadKey]).toEqual(["u-1"]);
    expect(box.value).toBe("Take this back");
    expect(document.activeElement).toBe(box);
  });

  it("sends staged quotes as blockquotes and restores them on Escape recall", () => {
    const { store, threadKey, box, send, write, clickSend } = mount();
    act(() => {
      useComposerQuotesStore.getState().addQuote(threadKey, "hook blocked turn");
    });
    expect(screen.getByTestId("composer-quote").textContent).toContain("hook blocked turn");
    write("Why?");
    clickSend();

    expect(send).toHaveBeenCalledExactlyOnceWith("> hook blocked turn\n\nWhy?", [], [], expect.any(Function), undefined);
    expect(screen.queryByTestId("composer-quotes")).toBeNull();

    act(() => store.getState().ingest({
      seq: 1, ts_ms: 1, kind: "user_message", payload: { text: "> hook blocked turn\n\nWhy?" },
    } as AgentChatEvent));

    expect(fireEvent.keyDown(window, { key: "Escape" })).toBe(false);
    expect(box.value).toBe("Why?");
    expect(screen.getByTestId("composer-quote").textContent).toContain("hook blocked turn");
  });

  it("sends staged debug data ahead of the typed text and restores it on Escape recall", () => {
    const { store, threadKey, box, send, write, clickSend } = mount();
    const block = "[Debug Session]\nProgram: blog.py, paused at a breakpoint.";
    expect((screen.getByTestId("thread-send") as HTMLButtonElement).disabled).toBe(true);
    act(() => {
      useDebugContextStore.getState().add(threadKey, {
        sessionId: "s1", text: block, label: { program: "blog.py", kind: "session", reason: "breakpoint" },
      });
    });
    expect(screen.getByTestId("composer-debug-item").textContent).toBe("blog.py · Paused at a breakpoint");
    // The attachment alone is enough to send.
    expect((screen.getByTestId("thread-send") as HTMLButtonElement).disabled).toBe(false);
    write("Why does this fail?");
    clickSend();

    expect(send).toHaveBeenCalledExactlyOnceWith(`${block}\n\nWhy does this fail?`, [], [], expect.any(Function), undefined);
    expect(screen.queryByTestId("composer-debug-context")).toBeNull();

    act(() => store.getState().ingest({
      seq: 1, ts_ms: 1, kind: "user_message", payload: { text: `${block}\n\nWhy does this fail?` },
    } as AgentChatEvent));

    expect(fireEvent.keyDown(window, { key: "Escape" })).toBe(false);
    expect(box.value).toBe("Why does this fail?");
    expect(screen.getByTestId("composer-debug-item").textContent).toBe("blog.py · Paused at a breakpoint");
  });

  it("hides browser-annotation screenshots from the separate thumbnail strip while still sending them to the runner", async () => {
    const samplePng = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=";
    const uploadDeferred = deferred<Response>();
    vi.spyOn(globalThis, "fetch").mockImplementation(() => uploadDeferred.promise);

    const { store, threadKey, send, clickSend } = mount();

    act(() => {
      useBrowserAnnotationsStore.getState().upsertLiveBundle(threadKey, {
        id: "live:browser",
        url: "https://github.com/Dodaios/Dodaios",
        annotations: [
          {
            id: "ann-1",
            number: 1,
            kind: "region",
            url: "https://github.com/Dodaios/Dodaios",
            comment: "Align this card",
            rect: { x: 10, y: 10, width: 200, height: 100 },
            pageRect: { x: 10, y: 10, width: 200, height: 100 },
            viewport: { width: 1280, height: 800, scrollX: 0, scrollY: 0, dpr: 1 },
            createdAt: 1700000000000,
          },
        ],
        screenshotDataUrl: samplePng,
      });
    });

    // While the annotated screenshot uploads silently in the background, no orphan strip or spinner box appears
    expect(screen.getByTestId("composer-browser-annotation-screenshot")).toBeTruthy();
    expect(screen.queryByTestId("chat-attachments")).toBeNull();

    await act(async () => {
      uploadDeferred.resolve(
        new Response(
          JSON.stringify({
            cwd: "/project",
            attachments: [
              {
                name: LIVE_ANNOTATION_SCREENSHOT_NAME,
                reference: "@.jarvis/drops/browser-annotations.png",
                kind: "image",
                detail: "PNG screenshot",
                described_by: "none",
                note: "",
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      );
      await Promise.resolve();
    });

    // Even after upload finishes, browser-annotations.png stays inside the card badge (not a floating tile)
    expect(screen.queryByTestId("chat-attachments")).toBeNull();

    // A regular manual attachment still appears normally in ChatAttachmentStrip
    act(() => {
      restoreHeldFiles(store, threadKey, {
        attachments: [
          {
            name: "manual.png",
            reference: "@.jarvis/drops/manual.png",
            kind: "image",
            detail: "Manual image",
            described_by: "none",
            note: "",
          },
        ],
        previews: { "@.jarvis/drops/manual.png": "blob:http://localhost/manual" },
      });
    });

    expect(screen.getByTestId("chat-attachments")).toBeTruthy();
    expect(screen.getByTestId("chat-attachment-manual.png")).toBeTruthy();
    expect(screen.queryByTestId(`chat-attachment-${LIVE_ANNOTATION_SCREENSHOT_NAME}`)).toBeNull();

    // Sending still delivers BOTH the annotated browser screenshot and the manual attachment to the coding-agent runner
    clickSend();
    await waitFor(() => expect(send).toHaveBeenCalledTimes(1));
    const [sentText, sentAttachments] = send.mock.calls[0];
    expect(sentText).toContain("[In-App Browser Annotations]");
    expect(sentText).toContain("Align this card");
    expect((sentAttachments ?? []).map((a) => a.name)).toEqual(
      expect.arrayContaining([LIVE_ANNOTATION_SCREENSHOT_NAME, "manual.png"]),
    );
  });

  it("removes the hidden browser-annotation screenshot cleanly when the annotation bundle is removed", async () => {
    const samplePng = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=";
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({
          cwd: "/project",
          attachments: [
            {
              name: LIVE_ANNOTATION_SCREENSHOT_NAME,
              reference: "@.jarvis/drops/browser-annotations.png",
              kind: "image",
              detail: "PNG screenshot",
              described_by: "none",
              note: "",
            },
          ],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    const { threadKey, send, write, clickSend } = mount();

    await act(async () => {
      useBrowserAnnotationsStore.getState().upsertLiveBundle(threadKey, {
        id: "live:browser",
        url: "https://github.com/Dodaios/Dodaios",
        annotations: [
          {
            id: "ann-1",
            number: 1,
            kind: "region",
            url: "https://github.com/Dodaios/Dodaios",
            comment: "Drop me",
            rect: { x: 10, y: 10, width: 100, height: 80 },
            pageRect: { x: 10, y: 10, width: 100, height: 80 },
            viewport: { width: 1280, height: 800, scrollX: 0, scrollY: 0, dpr: 1 },
            createdAt: 1700000000000,
          },
        ],
        screenshotDataUrl: samplePng,
      });
      await Promise.resolve();
    });

    await waitFor(() => expect((screen.getByTestId("thread-send") as HTMLButtonElement).disabled).toBe(false));

    fireEvent.click(screen.getByTestId("composer-browser-annotation-remove"));
    expect(screen.queryByTestId("composer-browser-annotations")).toBeNull();
    expect(screen.queryByTestId("chat-attachments")).toBeNull();

    write("Just text");
    clickSend();
    expect(send).toHaveBeenCalledExactlyOnceWith("Just text", [], [], expect.any(Function), undefined);
  });

  it("hides the entire sub-agent tray while a question card is open and restores it with live status", () => {
    const { store, threadKey, show } = mount();
    const renderDock = () => {
      const entries = listSubagents(store.getState().timeline.items);
      return <SubagentDock entries={entries} openId={null} onOpen={vi.fn()} />;
    };
    act(() => {
      store.getState().ingest({ seq: 1, ts_ms: 1000, kind: "turn_started", payload: { turn_id: "t1" } });
      store.getState().ingest({
        seq: 2, ts_ms: 1010, kind: "subagent_started",
        payload: { turn_id: "t1", agent_id: "a1", description: "Audit layout", status: "running", background: true },
      });
    });
    show(threadKey, true, renderDock());

    // Expand the dock so header, progress bar and rows are all visible before the question arrives.
    fireEvent.click(screen.getByTestId("thread-subagent-dock-toggle"));
    expect(screen.getByTestId("thread-subagent-dock")).toBeTruthy();
    expect(screen.getByTestId("thread-subagent-dock-list")).toBeTruthy();
    expect(screen.getByTestId("thread-subagent-progress")).toBeTruthy();

    // Open a question card: the entire sub-agent tray must disappear with no leftover strip.
    act(() => {
      store.getState().ingest({
        seq: 3, ts_ms: 1020, kind: "question_required",
        payload: {
          turn_id: "t1", question_id: "q1",
          questions: [{ question: "Which section?", options: [{ label: "Heading" }, { label: "Body" }] }],
        },
      });
    });
    show(threadKey, true, renderDock());
    expect(screen.getByTestId("thread-question")).toBeTruthy();
    expect(screen.queryByTestId("thread-subagent-dock")).toBeNull();
    expect(screen.queryByTestId("thread-subagent-dock-list")).toBeNull();
    expect(screen.queryByTestId("thread-subagent-progress")).toBeNull();

    // Collapsing the question card keeps the panel open, so the tray stays hidden.
    fireEvent.click(screen.getByRole("button", { name: /close/i }));
    expect(screen.queryByTestId("thread-subagent-dock")).toBeNull();

    // Sub-agent finishes while the question is open, then question resolves: tray restores with "done" status.
    act(() => {
      store.getState().ingest({
        seq: 4, ts_ms: 1030, kind: "subagent_finished",
        payload: { turn_id: "t1", agent_id: "a1", status: "done", summary: "All clean" },
      });
      store.getState().ingest({
        seq: 5, ts_ms: 1040, kind: "question_resolved",
        payload: { turn_id: "t1", question_id: "q1", answers: [{ option_index: 0 }] },
      });
    });
    show(threadKey, true, renderDock());
    expect(screen.queryByTestId("thread-question")).toBeNull();
    expect(screen.getByTestId("thread-subagent-dock")).toBeTruthy();
    expect(screen.getByTestId("thread-subagent-count").textContent).toContain("1 sub-agent");
    expect(screen.getByTestId("thread-subagent-count").textContent).not.toContain("working");
  });

  it("keeps the sub-agent tray hidden across multiple questions, submission delays, and errors", async () => {
    const firstSubmit = deferred<void>();
    const retrySubmit = deferred<void>();
    const submitQuestion = vi.fn()
      .mockImplementationOnce(() => firstSubmit.promise)
      .mockImplementationOnce(() => retrySubmit.promise);
    const { store, threadKey, show } = mount();
    store.setState({ submitQuestion });

    const renderDock = () => (
      <SubagentDock entries={listSubagents(store.getState().timeline.items)} openId={null} onOpen={vi.fn()} />
    );
    act(() => {
      store.getState().ingest({ seq: 1, ts_ms: 1000, kind: "turn_started", payload: { turn_id: "t1" } });
      store.getState().ingest({
        seq: 2, ts_ms: 1010, kind: "subagent_started",
        payload: { turn_id: "t1", agent_id: "a1", description: "Check docs", background: true },
      });
      store.getState().ingest({
        seq: 3, ts_ms: 1020, kind: "question_required",
        payload: {
          turn_id: "t1", question_id: "q-multi",
          questions: [
            { question: "First choice?", options: [{ label: "Alpha" }, { label: "Beta" }] },
            { question: "Second choice?", options: [{ label: "One" }, { label: "Two" }] },
          ],
        },
      });
    });
    show(threadKey, true, renderDock());
    expect(screen.queryByTestId("thread-subagent-dock")).toBeNull();

    // Advance from question 1 to question 2.
    fireEvent.click(screen.getByRole("button", { name: /Alpha/i }));
    expect(screen.getByText("Second choice?")).toBeTruthy();
    expect(screen.queryByTestId("thread-subagent-dock")).toBeNull();

    // Pick question 2 and submit: stays hidden while request is in-flight.
    fireEvent.click(screen.getByRole("button", { name: /One/i }));
    fireEvent.click(screen.getByTestId("thread-question-continue"));
    await waitFor(() => expect(submitQuestion).toHaveBeenCalledTimes(1));
    expect(screen.queryByTestId("thread-subagent-dock")).toBeNull();

    // Submission fails with an error: panel stays open with alert and tray stays hidden.
    await act(async () => {
      firstSubmit.reject(new Error("Network timeout"));
      await Promise.resolve();
    });
    await waitFor(() => expect(screen.getByText("Network timeout")).toBeTruthy());
    expect(screen.queryByTestId("thread-subagent-dock")).toBeNull();

    // Retry succeeds, stays hidden until the server's question_resolved arrives, then restores.
    fireEvent.click(screen.getByTestId("thread-question-continue"));
    await waitFor(() => expect(submitQuestion).toHaveBeenCalledTimes(2));
    expect(screen.queryByTestId("thread-subagent-dock")).toBeNull();
    await act(async () => {
      retrySubmit.resolve();
      await Promise.resolve();
    });
    expect(screen.queryByTestId("thread-subagent-dock")).toBeNull();
    act(() => {
      store.getState().ingest({
        seq: 4, ts_ms: 1050, kind: "question_resolved",
        payload: { turn_id: "t1", question_id: "q-multi", answers: [{ option_index: 0 }, { option_index: 0 }] },
      });
    });
    show(threadKey, true, renderDock());
    expect(screen.queryByTestId("thread-question")).toBeNull();
    expect(screen.getByTestId("thread-subagent-dock")).toBeTruthy();
  });

  it("updates tray visibility immediately when switching between threads with and without open questions", () => {
    const { store, session, threadKey, show } = mount();
    const renderDock = () => (
      <SubagentDock entries={listSubagents(store.getState().timeline.items)} openId={null} onOpen={vi.fn()} />
    );
    act(() => {
      store.getState().ingest({ seq: 1, ts_ms: 1000, kind: "turn_started", payload: { turn_id: "t1" } });
      store.getState().ingest({
        seq: 2, ts_ms: 1010, kind: "subagent_started",
        payload: { turn_id: "t1", agent_id: "a1", description: "Worker A", background: true },
      });
      store.getState().ingest({
        seq: 3, ts_ms: 1020, kind: "question_required",
        payload: {
          turn_id: "t1", question_id: "q-thread-1",
          questions: [{ question: "Proceed?", options: [{ label: "Go" }] }],
        },
      });
    });
    show(threadKey, true, renderDock());
    expect(screen.getByTestId("thread-question")).toBeTruthy();
    expect(screen.queryByTestId("thread-subagent-dock")).toBeNull();

    // Switch to another thread that has sub-agents but no open question.
    const otherKey = "composer-other-thread";
    act(() => {
      store.setState({
        activeSessionId: otherKey,
        activeSession: { ...session, session_id: otherKey },
        timeline: EMPTY_TIMELINE,
      });
      store.getState().ingest({ seq: 1, ts_ms: 2000, kind: "turn_started", payload: { turn_id: "t2" } });
      store.getState().ingest({
        seq: 2, ts_ms: 2010, kind: "subagent_started",
        payload: { turn_id: "t2", agent_id: "a2", description: "Worker B", background: true },
      });
    });
    show(otherKey, true, renderDock());
    expect(screen.queryByTestId("thread-question")).toBeNull();
    expect(screen.getByTestId("thread-subagent-dock")).toBeTruthy();
  });
});
