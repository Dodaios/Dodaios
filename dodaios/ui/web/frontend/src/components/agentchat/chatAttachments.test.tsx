import { act, cleanup, fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AgentComposer } from "@/components/agentchat/AgentComposer";
import { AgentChatStoreProvider } from "@/components/agentchat/AgentChatStoreContext";
import { EMPTY_TIMELINE, reduceEvent } from "@/components/agentchat/reduce";
import { forgetHeldFiles, useChatAttachments } from "@/components/agentchat/useChatAttachments";
import { useFileDropGuard } from "@/hooks/useFileDropGuard";
import { useAgentChatStore } from "@/store/agentChat";
import { useEventStore } from "@/store/events";
import { ChatAttachmentStrip } from "@/components/agentchat/ChatAttachmentStrip";
import { EditContextMenu } from "@/components/EditContextMenu";
import type { AgentChatCatalog, ChatAttachment } from "@/lib/agentChatApi";
import { WORKSPACE_PATH_TYPE, setWorkspaceDragPaths } from "@/components/agentic/paneDrop";
import { NATIVE_DROP_EVENT } from "@/lib/nativeDrop";

/**
 * Files in the chat composer — the drop, the paste, and what travels with the
 * message.
 *
 * The two chats (the front page and the Agentic IDE's chat mode) share this
 * one composer, so everything asserted here holds for both. What is under test
 * is that a file reaches the backend at all and that its CONTENTS ride along
 * with the sentence: a chat can be answered by a coding CLI or a text-only
 * model, and a bare path leaves those with a filename and a pronoun.
 */

const CATALOG: AgentChatCatalog = {
  default_cwd: "C:\\work",
  shell: "pwsh",
  providers: [
    {
      id: "claude-api",
      label: "Anthropic Claude",
      family: "claude",
      runner: "claude-cli",
      models_source: "curated",
      curated_models: [{ id: "claude-opus-5", label: "Claude Opus 5" }],
      default_model: "",
      keyless: false,
      native_resume: true,
      effort_levels: ["low", "high"],
      default_effort: "high",
      permission_modes: [{ id: "default", label: "Ask before acting", description: "" }],
      default_permission_mode: "default",
      cli_installed: true,
    },
  ],
};

const ATTACHMENT = {
  name: "shot.png",
  reference: '".jarvis/drops/shot.png"',
  kind: "image" as const,
  detail: "A composer with no attach button.",
  described_by: "vision" as const,
  note: "",
};

function seed(overrides: Record<string, unknown> = {}) {
  useAgentChatStore.setState({
    catalog: CATALOG,
    connections: [{ jarvis: "claude-api", key_set: true, is_active_brain: true }],
    catalogError: null,
    backendOutdated: false,
    liveModels: {},
    sessions: [],
    activeSessionId: "s-1",
    activeSession: null,
    timeline: EMPTY_TIMELINE,
    draft: {
      provider: "claude-api",
      model: "",
      effort: "high",
      permissionMode: "default",
      buildMode: "default",
      cwd: "C:\\work",
    },
    busy: false,
    lastError: null,
    loadCatalog: async () => {},
    loadSessions: async () => {},
    loadModels: async () => {},
    ...overrides,
  });
}

function composer() {
  return render(
    <AgentChatStoreProvider store={useAgentChatStore}>
      <AgentComposer />
    </AgentChatStoreProvider>,
  );
}

function composerWithEditMenu() {
  // Desktop window without the native text menu: the app menu handles fields.
  (window as unknown as { __JARVIS_EMBEDDED_DESKTOP?: boolean }).__JARVIS_EMBEDDED_DESKTOP = true;
  return render(
    <AgentChatStoreProvider store={useAgentChatStore}>
      <AgentComposer />
      <EditContextMenu />
    </AgentChatStoreProvider>,
  );
}

/** A DataTransfer stand-in: jsdom's own carries neither files nor types. */
function transfer(files: File[]) {
  return {
    files,
    items: files.map((file) => ({ kind: "file", type: file.type, getAsFile: () => file })),
    types: files.length ? ["Files"] : [],
    getData: () => "",
    dropEffect: "none",
  };
}

describe("chat composer attachments", () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    window.localStorage.clear();
    useEventStore.setState({ connected: true, wsWarming: false, assistantName: "Jarvis" });
    seed();
    fetchMock = vi.fn(async (url: string) => {
      if (String(url).includes("/api/agent-chat/attachments")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ attachments: [ATTACHMENT], cwd: "C:\\work" }),
        } as Response;
      }
      return { ok: true, status: 200, json: async () => ({ turn_id: "t-1" }) } as Response;
    });
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    delete (window as unknown as { __JARVIS_EMBEDDED_DESKTOP?: boolean }).__JARVIS_EMBEDDED_DESKTOP;
    cleanup();
    // Held files outlive the composer; a test's picture must not leak into the next.
    forgetHeldFiles(useAgentChatStore);
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it.each([
    ["C:\\work", "C:\\work\\screen.png"],
    ["/home/user/space", "/home/user/space/screen.png"],
  ])("previews an existing image in %s before upload, preserving its original draft", async (cwd, path) => {
    let finish!: (response: Response) => void;
    fetchMock.mockImplementation(() => new Promise<Response>(resolve => { finish = resolve; }));
    const owner = {};
    const initialProps = { cwd, key: "first" };
    const view = renderHook(({ cwd, key }) => useChatAttachments(
      { cwd, sessionId: key, provider: "test", surface: "agent" }, vi.fn(), { owner, key },
    ), { initialProps });
    act(() => view.result.current.attachPaths([path]));
    const preview = view.result.current.pending[0].previewUrl!;
    const parsed = new URL(preview, window.location.origin);
    expect(parsed.pathname).toBe("/api/agent-chat/attachments/file");
    expect(parsed.searchParams.get("cwd")).toBe(cwd);
    expect(parsed.searchParams.get("reference")).toBe('"screen.png"');
    view.rerender({ cwd: "/different", key: "other" });
    expect(view.result.current.pending).toHaveLength(0);
    await act(async () => finish(new Response(JSON.stringify({
      cwd, attachments: [{ ...ATTACHMENT, name: "screen.png", reference: "@screen.png" }],
    }))));
    expect(view.result.current.attachments).toHaveLength(0);
    view.rerender(initialProps);
    expect(view.result.current.previews["@screen.png"]).toBe(preview);
    view.unmount();
    forgetHeldFiles(owner);
  });

  it("never tries an outside file, sibling, traversal or network path before the copy is authorized", () => {
    fetchMock.mockImplementation(() => new Promise<Response>(() => {}));
    const { result } = renderHook(() => useChatAttachments(
      { cwd: "C:\\work", sessionId: "first", provider: "test", surface: "agent" }, vi.fn(),
    ));
    const paths = ["C:\\work-old\\shot.png", "C:\\work\\..\\shot.png", "C:\\other\\shot.png", "\\\\server\\share\\shot.png", "shot.png"];
    act(() => result.current.attachPaths(paths));
    expect(result.current.pending).toHaveLength(paths.length);
    expect(result.current.pending.some(item => item.previewUrl)).toBe(false);
  });

  it("switches to the receipt URL if the backend places an image in a different folder", async () => {
    const { result } = renderHook(() => useChatAttachments(
      { cwd: "/first", sessionId: "first", provider: "test", surface: "agent" }, vi.fn(),
    ));
    act(() => result.current.attachPaths(["/first/shot.png"]));
    const preview = result.current.pending[0].previewUrl;
    expect(preview).toBeTruthy();
    await waitFor(() => expect(result.current.pending).toHaveLength(0));
    const stored = result.current.previews[ATTACHMENT.reference];
    expect(stored).not.toBe(preview);
    expect(new URL(stored, window.location.origin).searchParams.get("cwd")).toBe("C:\\work");
  });

  it("takes a pasted image and shows it without a read receipt", async () => {
    composer();
    const box = screen.getByTestId("composer-chip-field");
    const png = new File([new Uint8Array([1, 2, 3])], "image.png", { type: "image/png" });

    await act(async () => {
      fireEvent.paste(box, { clipboardData: transfer([png]) });
    });

    await waitFor(() => expect(screen.getByTestId("chat-attachment-shot.png")).toBeDefined());
    // The strip shows the file alone, as the thread composer does; the
    // described / not described receipt is gone.
    expect(screen.getByTestId("chat-attachment-shot.png").textContent).not.toContain("described");

    const [url, init] = fetchMock.mock.calls.find(([u]) =>
      String(u).includes("/attachments"),
    ) as [string, RequestInit];
    expect(url).toContain("/api/agent-chat/attachments");
    expect((init.body as FormData).get("session_id")).toBe("s-1");
  });

  it("attaches Explorer files through the desktop context-menu Paste action", async () => {
    fetchMock.mockImplementation(async (url: string) => {
      if (String(url).includes("/api/clipboard/files")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ paths: ["C:\\drop\\shot.png"] }),
        } as Response;
      }
      if (String(url).includes("/api/agent-chat/attachments")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ attachments: [ATTACHMENT], cwd: "C:\\work" }),
        } as Response;
      }
      return { ok: true, status: 200, json: async () => ({}) } as Response;
    });
    composerWithEditMenu();
    const box = screen.getByTestId("composer-chip-field");

    fireEvent.contextMenu(box, { clientX: 40, clientY: 40 });
    await act(async () => {
      fireEvent.click(screen.getByRole("menuitem", { name: /Paste/i }));
    });

    await waitFor(() => expect(screen.getByTestId("chat-attachment-shot.png")).toBeDefined());
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes("/api/clipboard/files"))).toBe(true);
  });

  it("keeps multiple context-menu files usable once after repeated Paste", async () => {
    const paths = ["C:\\drop\\shot.png", "C:\\drop\\notes.txt"];
    fetchMock.mockImplementation(async (url: string) => ({
      ok: true,
      status: 200,
      json: async () => String(url).includes("/api/clipboard/files")
        ? { paths }
        : { attachments: [ATTACHMENT, { ...ATTACHMENT, name: "notes.txt", reference: "notes.txt" }], cwd: "C:\\work" },
    } as Response));
    composerWithEditMenu();
    const box = screen.getByTestId("composer-chip-field");
    for (let attempt = 0; attempt < 2; attempt++) {
      fireEvent.contextMenu(box, { clientX: 40, clientY: 40 });
      await act(async () => {
        fireEvent.click(screen.getByRole("menuitem", { name: /Paste/i }));
      });
      await waitFor(() => {
        expect(screen.getAllByTestId("chat-attachment-shot.png")).toHaveLength(1);
        expect(screen.getAllByTestId("chat-attachment-notes.txt")).toHaveLength(1);
      });
    }
    const uploads = fetchMock.mock.calls.filter(([url]) => String(url).includes("/attachments"));
    expect(uploads).toHaveLength(2);
    for (const [, init] of uploads) {
      expect((init!.body as FormData).get("paths")).toBe(paths.join("\n"));
    }
  });

  it("leaves a pasted TEXT alone so ordinary copy-paste keeps working", async () => {
    composer();
    const box = screen.getByTestId("composer-chip-field");

    const event = new Event("paste", { bubbles: true, cancelable: true });
    Object.defineProperty(event, "clipboardData", { value: transfer([]) });
    await act(async () => {
      box.dispatchEvent(event);
    });

    // Not claimed, not prevented: the browser inserts the text itself.
    expect(event.defaultPrevented).toBe(false);
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/attachments"))).toBe(false);
  });

  it("takes a dropped file and arms the drop overlay while the drag is over", async () => {
    composer();
    const card = screen.getByTestId("agent-composer");
    const png = new File([new Uint8Array([1])], "shot.png", { type: "image/png" });

    fireEvent.dragEnter(card, { dataTransfer: transfer([png]) });
    expect(screen.getByTestId("composer-drop-overlay")).toBeDefined();

    await act(async () => {
      fireEvent.drop(card, { dataTransfer: transfer([png]) });
    });

    await waitFor(() => expect(screen.getByTestId("chat-attachment-shot.png")).toBeDefined());
    expect(screen.queryByTestId("composer-drop-overlay")).toBeNull();
  });

  it("sends the attachments with the sentence and then holds none", async () => {
    const send = vi.fn(async () => {});
    seed({ send });
    composer();
    const box = screen.getByTestId("composer-chip-field");
    const png = new File([new Uint8Array([1])], "image.png", { type: "image/png" });

    await act(async () => {
      fireEvent.paste(box, { clipboardData: transfer([png]) });
    });
    await waitFor(() => expect(screen.getByTestId("chat-attachment-shot.png")).toBeDefined());

    box.textContent = "what is wrong here";
    fireEvent.input(box);
    await act(async () => {
      fireEvent.click(screen.getByTestId("composer-send"));
    });

    expect(send).toHaveBeenCalledWith("what is wrong here", [ATTACHMENT]);
    // Cleared on send: the next message must not silently re-send the picture.
    expect(screen.queryByTestId("chat-attachment-shot.png")).toBeNull();
  });

  it.each([WORKSPACE_PATH_TYPE, "text/uri-list", "text/plain"])(
    "does not request a local attachment from foreign %s data",
    async (type) => {
      composer();
      await act(async () => {
        fireEvent.drop(screen.getByTestId("agent-composer"), {
          dataTransfer: {
            ...transfer([]),
            types: [type],
            getData: (format: string) => format === type ? "file:///private/secret.txt" : "",
          },
        });
      });
      expect(fetchMock.mock.calls.some(([url]) => String(url).includes("/attachments"))).toBe(false);
    },
  );

  it("resolves a bare file reference dragged from chat output before attaching it", async () => {
    fetchMock.mockImplementation(async (url: string) => {
      if (String(url).includes("/api/agent-chat/typeahead")) {
        return new Response(
          JSON.stringify({
            trigger: "@",
            truncated: false,
            items: [{
              value: "dodaios/ui/web/dist/assets/ThreadTree-wQvvjHd6.js",
              label: "ThreadTree-wQvvjHd6.js",
              hint: "",
              kind: "file",
              group: "",
            }],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (String(url).includes("/api/agent-chat/attachments")) {
        return new Response(
          JSON.stringify({
            attachments: [{
              name: "ThreadTree-wQvvjHd6.js",
              kind: "code",
              reference: "@dodaios/ui/web/dist/assets/ThreadTree-wQvvjHd6.js",
              description: "JS bundle",
              error: "",
            }],
            cwd: "C:/Repo",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
    });

    composer();
    const data = new Map<string, string>();
    const dt = {
      ...transfer([]),
      setData: (type: string, value: string) => { data.set(type, value); },
      getData: (type: string) => data.get(type) ?? "",
      get types() { return [...data.keys()]; },
    } as unknown as DataTransfer;
    setWorkspaceDragPaths(dt, ["C:/Repo/ThreadTree-wQvvjHd6.js"], {
      rawPath: "ThreadTree-wQvvjHd6.js",
      folder: "C:/Repo",
    });

    const card = screen.getByTestId("agent-composer");
    await act(async () => {
      fireEvent.drop(card, { dataTransfer: dt });
    });

    await waitFor(() => expect(screen.getByTestId("chat-attachment-ThreadTree-wQvvjHd6.js")).toBeDefined());
    const [, init] = fetchMock.mock.calls.find(([url]) => String(url).includes("/attachments")) as [string, RequestInit];
    expect((init.body as FormData).get("paths")).toBe("C:/Repo/dodaios/ui/web/dist/assets/ThreadTree-wQvvjHd6.js");
  });

  it("uses offered bytes even when a native hint names another local file", async () => {
    vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", true);
    composer();
    const png = new File(["offered bytes"], "shot.png", { type: "image/png" });
    await act(async () => {
      fireEvent.drop(screen.getByTestId("agent-composer"), { dataTransfer: transfer([png]) });
      window.dispatchEvent(new CustomEvent(NATIVE_DROP_EVENT, {
        detail: { paths: ["/private/shot.png"], names: ["shot.png"] },
      }));
    });
    await waitFor(() => expect(screen.getByTestId("chat-attachment-shot.png")).toBeDefined());
    const [, init] = fetchMock.mock.calls.find(([url]) => String(url).includes("/attachments")) as [string, RequestInit];
    expect((init.body as FormData).get("paths")).toBeNull();
    expect((init.body as FormData).getAll("files")).toHaveLength(1);
  });

  it("lets a picture alone be the whole message", async () => {
    const send = vi.fn(async () => {});
    seed({ send });
    composer();
    const box = screen.getByTestId("composer-chip-field");
    const png = new File([new Uint8Array([1])], "image.png", { type: "image/png" });

    await act(async () => {
      fireEvent.paste(box, { clipboardData: transfer([png]) });
    });
    await waitFor(() => expect(screen.getByTestId("chat-attachment-shot.png")).toBeDefined());

    await act(async () => {
      fireEvent.click(screen.getByTestId("composer-send"));
    });
    expect(send).toHaveBeenCalledWith("", [ATTACHMENT]);
  });
});

describe("the timeline's receipt for a message that carried files", () => {
  it("shows the sentence that was typed, not the composed prompt", () => {
    const tl = reduceEvent(EMPTY_TIMELINE, {
      seq: 1,
      ts_ms: 10,
      kind: "user_message",
      payload: {
        text: "what is wrong here\n\n<attachment name=\"shot.png\">…</attachment>",
        typed: "what is wrong here",
        attachments: [{ name: "shot.png", kind: "image", described_by: "vision" }],
      },
    });
    const item = tl.items[0];
    expect(item.type).toBe("user");
    if (item.type !== "user") return;
    expect(item.text).toBe("what is wrong here");
    expect(item.attachments).toEqual([
      { name: "shot.png", kind: "image", describedBy: "vision" },
    ]);
  });

  it("leaves an ordinary message exactly as it was", () => {
    const tl = reduceEvent(EMPTY_TIMELINE, {
      seq: 1,
      ts_ms: 10,
      kind: "user_message",
      payload: { text: "hello" },
    });
    const item = tl.items[0];
    if (item.type !== "user") throw new Error("expected a user item");
    expect(item.text).toBe("hello");
    expect(item.attachments).toEqual([]);
  });
});

describe("the thumbnail strip", () => {
  it("shows the picture alone, without a read receipt", () => {
    render(
      <ChatAttachmentStrip
        look="thumbnail"
        attachments={[{ name: "shot.png", reference: "shot.png", kind: "image", described_by: "none", detail: "", note: "" } as unknown as ChatAttachment]}
        analyzing={0}
        onRemove={() => {}}
        previews={{ "shot.png": "blob:shot" }}
      />,
    );
    const card = screen.getByTestId("chat-attachment-shot.png");
    expect(card.querySelector("img")?.getAttribute("src")).toBe("blob:shot");
    expect(card.textContent).not.toContain("not described");
  });

  const held = (name: string, kind: string) =>
    ({ name, reference: name, kind, described_by: "none", detail: "", note: "" }) as unknown as ChatAttachment;

  it.each(["thumbnail", "card"] as const)("opens the picture at full size when it is pressed (%s)", (look) => {
    render(
      <ChatAttachmentStrip
        look={look}
        attachments={[held("shot.png", "image")]}
        analyzing={0}
        onRemove={() => {}}
        previews={{ "shot.png": "blob:shot" }}
      />,
    );
    expect(screen.queryByRole("dialog")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Enlarge shot.png" }));

    const viewer = screen.getByRole("dialog", { name: "shot.png" });
    expect(viewer.querySelector("img")?.getAttribute("src")).toBe("blob:shot");

    fireEvent.click(within(viewer).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    // Looking at the file did not take it off the message.
    expect(screen.getByTestId("chat-attachment-shot.png")).toBeTruthy();
  });

  it("plays a video in the viewer", () => {
    render(
      <ChatAttachmentStrip
        look="thumbnail"
        attachments={[held("clip.mp4", "file")]}
        analyzing={0}
        onRemove={() => {}}
        previews={{ "clip.mp4": "blob:clip" }}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Enlarge clip.mp4" }));
    const player = screen.getByRole("dialog", { name: "clip.mp4" }).querySelector("video");
    expect(player?.getAttribute("src")).toBe("blob:clip");
    expect(player?.hasAttribute("controls")).toBe(true);
  });

  it("removes a file without opening it", () => {
    const onRemove = vi.fn();
    render(
      <ChatAttachmentStrip
        look="thumbnail"
        attachments={[held("shot.png", "image")]}
        analyzing={0}
        onRemove={onRemove}
        previews={{ "shot.png": "blob:shot" }}
      />,
    );
    fireEvent.click(screen.getByTestId("chat-attachment-remove-shot.png"));
    expect(onRemove).toHaveBeenCalledWith("shot.png");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("offers nothing to open for a file with no picture", () => {
    render(
      <ChatAttachmentStrip
        look="thumbnail"
        attachments={[held("notes.pdf", "document")]}
        analyzing={0}
        onRemove={() => {}}
      />,
    );
    expect(screen.queryByRole("button", { name: "Enlarge notes.pdf" })).toBeNull();
  });

  it.each(["thumbnail", "card"] as const)("opens a pending picture before analysis and keeps it open on rename (%s)", (look) => {
    const preview = "blob:local-picture";
    const view = render(<ChatAttachmentStrip
      look={look} attachments={[]} pending={[{ id: "pending", name: "shot.png", kind: "image", media: "image", previewUrl: preview }]}
      analyzing={1} onRemove={() => {}}
    />);
    fireEvent.click(screen.getByRole("button", { name: "Enlarge shot.png" }));
    expect(screen.getByRole("dialog").querySelector("img")?.getAttribute("src")).toBe(preview);
    view.rerender(<ChatAttachmentStrip
      look={look} attachments={[held("renamed.png", "image")]} previews={{ "renamed.png": preview }}
      analyzing={0} onRemove={() => {}}
    />);
    const viewer = screen.getByRole("dialog", { name: "renamed.png" });
    expect(viewer.querySelector("img")?.getAttribute("src")).toBe(preview);
    fireEvent.click(within(viewer).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("tries a new picture even when an earlier picture with the same filename failed", () => {
    const strip = (src: string) => <ChatAttachmentStrip attachments={[held("shot.png", "image")]}
      analyzing={0} onRemove={() => {}} previews={{ "shot.png": src }} />;
    const view = render(strip("blob:failed"));
    fireEvent.error(screen.getByTestId("chat-attachment-shot.png").querySelector("img")!);
    expect(screen.queryByRole("button", { name: "Enlarge shot.png" })).toBeNull();
    view.rerender(strip("blob:next"));
    expect(screen.getByRole("button", { name: "Enlarge shot.png" })).toBeTruthy();
  });

  it.each(["thumbnail", "card"] as const)("renders optimistic pending previews immediately (%s)", (look) => {
    const onRemovePending = vi.fn();
    render(
      <ChatAttachmentStrip
        look={look}
        attachments={[]}
        pending={[
          {
            id: "pending-1",
            name: "shot.png",
            kind: "image",
            media: "image",
            previewUrl: "blob:pending-shot",
          },
        ]}
        analyzing={1}
        onRemove={() => {}}
        onRemovePending={onRemovePending}
      />,
    );
    const pendingCard = screen.getByTestId("chat-attachment-pending-shot.png");
    expect(pendingCard.getAttribute("aria-busy")).toBe("true");
    expect(pendingCard.querySelector("img")?.getAttribute("src")).toBe("blob:pending-shot");
    expect(screen.queryByTestId("chat-attachment-working")).toBeNull();

    fireEvent.click(screen.getByTestId("chat-attachment-pending-remove-shot.png"));
    expect(onRemovePending).toHaveBeenCalledWith("pending-1");
  });
});

describe("the app-wide file drop guard", () => {
  function Guarded() {
    useFileDropGuard();
    return <div data-testid="page">nothing here takes files</div>;
  }

  afterEach(cleanup);

  /** A drop event carrying `types`, with `preventDefault` observable. */
  function dropEvent(types: string[]) {
    const event = new Event("drop", { bubbles: true, cancelable: true });
    Object.defineProperty(event, "dataTransfer", {
      value: { ...transfer([]), types },
    });
    const prevent = vi.spyOn(event, "preventDefault");
    return { event, prevent };
  }

  it("swallows a file dropped on chrome that has no drop target", () => {
    render(<Guarded />);
    const { event, prevent } = dropEvent(["Files"]);
    window.dispatchEvent(event);
    // Prevented = the browser will NOT navigate away to the file, which inside
    // the desktop shell would take the whole app with it.
    expect(prevent).toHaveBeenCalled();
    expect(event.defaultPrevented).toBe(true);
  });

  it("keeps its hands off a drop a real target already claimed", () => {
    render(<Guarded />);
    const { event, prevent } = dropEvent(["Files"]);
    event.preventDefault(); // what a drop zone does, below window
    prevent.mockClear();
    window.dispatchEvent(event);
    // The guard saw `defaultPrevented` and stood down — it never touches an
    // event a target is already handling.
    expect(prevent).not.toHaveBeenCalled();
  });

  it("leaves dragged text and links to the browser", () => {
    render(<Guarded />);
    const { event, prevent } = dropEvent(["text/plain"]);
    window.dispatchEvent(event);
    expect(prevent).not.toHaveBeenCalled();
    expect(event.defaultPrevented).toBe(false);
  });
});
