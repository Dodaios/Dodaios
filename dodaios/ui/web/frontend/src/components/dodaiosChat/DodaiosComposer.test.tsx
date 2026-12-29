import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EMPTY_TIMELINE, type Timeline } from "@/components/agentchat/reduce";
import { clearSentPreviews, pendingPreviewFor } from "@/components/agentchat/sentPreviews";
import { forgetHeldFiles } from "@/components/agentchat/useChatAttachments";
import { resetTypeaheadCache } from "@/components/agentchat/useComposerTypeahead";
import { useAgentChatStore } from "@/store/agentChat";
import { useEventStore } from "@/store/events";
import { DodaiosComposer } from "./DodaiosComposer";

const RUNNING_TIMELINE: Timeline = {
  ...EMPTY_TIMELINE,
  items: [
    {
      type: "turn",
      id: "turn-live",
      provider: "google",
      model: "gemini-4-neon",
      effort: "medium",
      runner: "api",
      status: "running",
      startedMs: 1_000,
      durationMs: null,
      usage: null,
      liveUsage: null,
      costUsd: null,
      error: null,
      blocks: [
        {
          kind: "tool",
          callId: "c-live",
          name: "search_files",
          input: {},
          output: null,
          isError: false,
          durationMs: null,
          approval: null,
          startedMs: 1_100,
        },
      ],
    },
  ],
};

const originalSend = useAgentChatStore.getState().send;

it("types without a layout read per edit when native field sizing is available", () => {
  vi.stubGlobal("CSS", { ...globalThis.CSS, supports: () => true });
  renderComposer();
  const field = screen.getByTestId("dodaios-composer-input") as HTMLTextAreaElement;
  const height = vi.fn(() => 64);
  Object.defineProperty(field, "scrollHeight", { get: height });
  for (let n = 1; n <= 10; n++) fireEvent.change(field, { target: { value: "b".repeat(n) } });
  expect(field.value).toBe("bbbbbbbbbb");
  expect(height).not.toHaveBeenCalled();
});
const originalLoadCatalog = useAgentChatStore.getState().loadCatalog;

function renderComposer() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <DodaiosComposer />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  useEventStore.setState({ connected: true });
  useAgentChatStore.setState({
    activeSessionId: "s-dodaios",
    surface: "jarvis",
    catalog: {
      providers: [],
      default_provider: "google",
      default_model: "gemini-4-neon",
      default_effort: "medium",
      default_permission_mode: "ask",
    } as never,
    catalogStale: false,
    catalogError: null,
    connections: [],
    liveModels: {},
    timeline: EMPTY_TIMELINE,
    busy: false,
    lastError: null,
    locks: undefined,
    loadCatalog: vi.fn().mockResolvedValue(undefined),
    send: vi.fn().mockResolvedValue("sent"),
  });
});

afterEach(() => {
  cleanup();
  forgetHeldFiles(useAgentChatStore);
  clearSentPreviews();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  useAgentChatStore.setState({
    timeline: EMPTY_TIMELINE,
    busy: false,
    lastError: null,
    send: originalSend,
    loadCatalog: originalLoadCatalog,
  });
});

function fileTransfer(files: File[]) {
  return {
    files,
    items: files.map((file) => ({ kind: "file", type: file.type, getAsFile: () => file })),
    types: files.length ? ["Files"] : [],
    getData: () => "",
    dropEffect: "none",
  };
}

describe("DodaiosComposer", () => {
  it("keeps the bottom-right button as a disabled Send button while a turn is running and the input is empty", () => {
    useAgentChatStore.setState({
      timeline: RUNNING_TIMELINE,
      busy: true,
    });

    renderComposer();

    expect(screen.queryByTestId("dodaios-composer-stop")).toBeNull();
    const sendBtn = screen.getByTestId("dodaios-composer-send") as HTMLButtonElement;
    expect(sendBtn.disabled).toBe(true);
    expect(sendBtn.className).toContain("bg-secondary");
    expect(sendBtn.querySelector("svg")?.classList.contains("lucide-arrow-up")).toBe(true);
  });

  it("enables the Send button and sends a new message while a turn is already running", () => {
    const sendSpy = vi.fn().mockResolvedValue("sent");
    useAgentChatStore.setState({
      timeline: RUNNING_TIMELINE,
      busy: true,
      send: sendSpy,
    });

    renderComposer();

    const input = screen.getByTestId("dodaios-composer-input");
    fireEvent.change(input, { target: { value: "Follow-up while busy" } });

    expect(screen.queryByTestId("dodaios-composer-stop")).toBeNull();
    const sendBtn = screen.getByTestId("dodaios-composer-send") as HTMLButtonElement;
    expect(sendBtn.disabled).toBe(false);
    expect(sendBtn.className).toContain("bg-foreground");

    fireEvent.click(sendBtn);
    expect(sendSpy).toHaveBeenCalledWith("Follow-up while busy", []);
  });

  it("disables the Send button when disconnected even if text is entered", () => {
    useEventStore.setState({ connected: false });

    renderComposer();

    const input = screen.getByTestId("dodaios-composer-input");
    fireEvent.change(input, { target: { value: "Offline draft" } });

    const sendBtn = screen.getByTestId("dodaios-composer-send") as HTMLButtonElement;
    expect(sendBtn.disabled).toBe(true);
    expect(sendBtn.className).toContain("bg-secondary");
  });

  it("shows an immediate screenshot preview on drop before the backend upload responds", async () => {
    let resolveUpload!: (res: Response) => void;
    const fetchMock = vi.fn(() => new Promise<Response>((resolve) => { resolveUpload = resolve; }));
    vi.stubGlobal("fetch", fetchMock);
    const createUrl = vi.fn(() => "blob:instant-shot");
    const revokeUrl = vi.fn();
    URL.createObjectURL = createUrl;
    URL.revokeObjectURL = revokeUrl;

    renderComposer();

    const composer = screen.getByTestId("dodaios-composer");
    const png = new File([new Uint8Array([137, 80, 78, 71])], "screenshot.png", { type: "image/png" });

    fireEvent.dragEnter(composer, { dataTransfer: fileTransfer([png]) });
    expect(screen.getByTestId("dodaios-composer-drop-overlay")).toBeDefined();

    fireEvent.drop(composer, { dataTransfer: fileTransfer([png]) });
    expect(screen.queryByTestId("dodaios-composer-drop-overlay")).toBeNull();

    // Immediate optimistic preview — visible synchronously before the slow vision upload returns.
    const pendingCard = screen.getByTestId("chat-attachment-pending-screenshot.png");
    expect(pendingCard.getAttribute("aria-busy")).toBe("true");
    expect(pendingCard.querySelector("img")?.getAttribute("src")).toBe("blob:instant-shot");
    expect(createUrl).toHaveBeenCalledTimes(1);
    expect((screen.getByTestId("dodaios-composer-send") as HTMLButtonElement).disabled).toBe(true);

    // Backend eventually finishes (e.g. after a slow vision call or RateLimitError fallback).
    await act(async () => {
      resolveUpload(
        new Response(
          JSON.stringify({
            attachments: [
              {
                name: "20261211-182300-screenshot.png",
                reference: '".jarvis/drops/20261211-182300-screenshot.png"',
                kind: "image",
                detail: "",
                described_by: "none",
                note: "Could not be described (RateLimitError); it is attached as a file.",
              },
            ],
            cwd: "C:\\work",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      );
    });

    await waitFor(() =>
      expect(screen.getByTestId("chat-attachment-20261211-182300-screenshot.png")).toBeDefined(),
    );
    expect(screen.queryByTestId("chat-attachment-pending-screenshot.png")).toBeNull();
    // Reuses the exact same blob URL without creating a second one or revoking it mid-transition.
    expect(
      screen.getByTestId("chat-attachment-20261211-182300-screenshot.png").querySelector("img")?.getAttribute("src"),
    ).toBe("blob:instant-shot");
    expect(createUrl).toHaveBeenCalledTimes(1);
    expect(revokeUrl).not.toHaveBeenCalled();

    const sendBtn = screen.getByTestId("dodaios-composer-send") as HTMLButtonElement;
    expect(sendBtn.disabled).toBe(false);
    await act(async () => {
      fireEvent.click(sendBtn);
    });
    const sent = vi.mocked(useAgentChatStore.getState().send).mock.calls[0]?.[1]?.[0];
    expect(sent && pendingPreviewFor(sent)).toBe("blob:instant-shot");
  });

  it("cancels an in-flight screenshot drop when the user removes its pending preview", async () => {
    let resolveUpload!: (res: Response) => void;
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((resolve) => { resolveUpload = resolve; })));
    URL.createObjectURL = vi.fn(() => "blob:cancel-shot");
    const revokeUrl = vi.fn();
    URL.revokeObjectURL = revokeUrl;

    renderComposer();

    const composer = screen.getByTestId("dodaios-composer");
    const png = new File([new Uint8Array([1, 2, 3])], "cancel-me.png", { type: "image/png" });
    fireEvent.drop(composer, { dataTransfer: fileTransfer([png]) });

    expect(screen.getByTestId("chat-attachment-pending-cancel-me.png")).toBeDefined();
    fireEvent.click(screen.getByTestId("chat-attachment-pending-remove-cancel-me.png"));

    expect(screen.queryByTestId("chat-attachment-pending-cancel-me.png")).toBeNull();
    expect(revokeUrl).toHaveBeenCalledWith("blob:cancel-shot");

    await act(async () => {
      resolveUpload(
        new Response(
          JSON.stringify({
            attachments: [
              {
                name: "cancel-me.png",
                reference: '".jarvis/drops/cancel-me.png"',
                kind: "image",
                detail: "",
                described_by: "none",
                note: "",
              },
            ],
            cwd: "C:\\work",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      );
    });

    expect(screen.queryByTestId("chat-attachment-cancel-me.png")).toBeNull();
  });

  it("shows an immediate preview when pasting an image into DodaiosComposer and clears it on upload error", async () => {
    let rejectUpload!: (err: Error) => void;
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((_, reject) => { rejectUpload = reject; })));
    URL.createObjectURL = vi.fn(() => "blob:pasted-shot");
    const revokeUrl = vi.fn();
    URL.revokeObjectURL = revokeUrl;

    renderComposer();

    const input = screen.getByTestId("dodaios-composer-input");
    const png = new File([new Uint8Array([1, 2, 3])], "clip.png", { type: "image/png" });
    fireEvent.paste(input, { clipboardData: fileTransfer([png]) });

    const pending = screen.getByTestId("chat-attachment-pending-clip.png");
    expect(pending.querySelector("img")?.getAttribute("src")).toBe("blob:pasted-shot");

    await act(async () => {
      rejectUpload(new Error("upload failed"));
    });

    await waitFor(() => expect(screen.queryByTestId("chat-attachment-pending-clip.png")).toBeNull());
    expect(revokeUrl).toHaveBeenCalledWith("blob:pasted-shot");
    expect(screen.getByTestId("dodaios-composer-attach-error").textContent).toContain("upload failed");
  });

  it("keeps model, speed and effort controls shrink-safe inside dodaios-composer-controls", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/api/agent-chat/speeds")) {
          return new Response(JSON.stringify([{ id: "fast.scope", label: "Fast", cost: "extra" }]), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        return new Response(JSON.stringify({}), { status: 200, headers: { "Content-Type": "application/json" } });
      }),
    );

    useAgentChatStore.setState({
      catalog: {
        providers: [
          {
            id: "openai",
            label: "OpenAI",
            family: "openai",
            runner: "api",
            connected: true,
            keyless: false,
            models_source: "curated",
            speed_picker: true,
            default_model: "gpt-6.3-astra",
            curated_models: [
              {
                id: "gpt-6.3-astra",
                label: "GPT-6.3-Astra",
                efforts: ["low", "medium", "high"],
                default_effort: "medium",
              },
            ],
          },
        ],
        default_provider: "openai",
        default_model: "gpt-6.3-astra",
        default_effort: "medium",
        default_permission_mode: "ask",
      } as never,
      draft: {
        ...useAgentChatStore.getState().draft,
        provider: "openai",
        model: "gpt-6.3-astra",
        effort: "medium",
        speed: "fast.scope",
        permissionMode: "ask",
        cwd: "",
      },
    });

    renderComposer();

    const controls = screen.getByTestId("dodaios-composer-controls");
    expect(controls.className).toContain("min-w-0");
    expect(controls.className).toContain("dodaios-composer-controls");

    const modelBtn = screen.getByTestId("composer-model");
    expect(controls.contains(modelBtn)).toBe(true);
    expect(modelBtn.className).toContain("min-w-0");
    expect(modelBtn.className).toContain("max-w-full");

    const speedBtn = await screen.findByTestId("composer-speed");
    expect(controls.contains(speedBtn)).toBe(true);
    expect(speedBtn.textContent).toContain("Fast");

    const effortBtn = screen.getByTestId("dodaios-composer-effort");
    expect(controls.contains(effortBtn)).toBe(true);
    expect(effortBtn.parentElement?.className).toContain("min-w-0");
  });
});

describe("DodaiosComposer @ list", () => {
  const GMAIL = {
    id: "plugin:gmail", label: "Gmail", description: "Read and send mail", category: "plugins", group: "plugins",
    brand: "gmail", available: true, tool_names: [], skill: "",
  };

  beforeEach(() => {
    resetTypeaheadCache();
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const body = url.includes("/api/agent-chat/typeahead")
        ? { trigger: "@", truncated: false, items: [{ value: "Mailbox", label: "Mailbox", hint: "", kind: "agent", group: "teammates" }] }
        : url.includes("/api/agent-chat/tools") ? { items: [GMAIL], mode: "browse", total: 1 } : {};
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    useAgentChatStore.setState({
      catalog: {
        providers: [{
          id: "openai", label: "OpenAI", family: "openai", runner: "brain", keyless: false, models_source: "curated",
          curated_models: [], default_model: "", typeahead: ["/", "@"],
        }],
      } as never,
      draft: { ...useAgentChatStore.getState().draft, provider: "openai", model: "", permissionMode: "ask", cwd: "" },
    });
  });

  function type(text: string) {
    const box = screen.getByTestId("dodaios-composer-input") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: text } });
    return box;
  }
  const rows = () => screen.queryAllByTestId("composer-typeahead-item");

  it("lists agents, node types and connected plugins, and sends the plugin picked with Enter", async () => {
    renderComposer();
    const box = type("read @");
    await waitFor(() => expect(rows()).toHaveLength(8));
    expect(rows()[0].textContent).toContain("@Mailbox");
    expect(rows()[7].textContent).toContain("Gmail");

    type("read @gma");
    await waitFor(() => expect(rows()).toHaveLength(2));
    fireEvent.keyDown(box, { key: "ArrowDown" });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(box.value).toBe("read @gmail ");
    const send = vi.mocked(useAgentChatStore.getState().send);
    expect(send).not.toHaveBeenCalled();

    fireEvent.keyDown(box, { key: "Enter" });
    expect(send).toHaveBeenCalledWith("read @gmail", [], ["plugin:gmail"], undefined, undefined, undefined);
  });

  it("drops a picked plugin whose tag was deleted again", async () => {
    renderComposer();
    const box = type("@gma");
    await waitFor(() => expect(rows()).toHaveLength(2));
    fireEvent.click(rows()[1]);
    expect(box.value).toBe("@gmail ");
    type("hello");
    fireEvent.keyDown(box, { key: "Enter" });
    expect(useAgentChatStore.getState().send).toHaveBeenCalledWith("hello", []);
  });

  it("sets a node type's chip, sends it as the first line and restores it when sending fails", async () => {
    const send = vi.fn().mockResolvedValue("failed");
    useAgentChatStore.setState({ send });
    renderComposer();
    const box = type("@slid");
    await waitFor(() => expect(rows().some((row) => row.textContent?.startsWith("Dodaios Slides"))).toBe(true));
    fireEvent.click(rows().find((row) => row.textContent?.startsWith("Dodaios Slides"))!);
    expect(screen.getByTestId("node-request-chip").textContent).toBe("Dodaios Slides");
    expect(box.value).toBe("");

    type("our roadmap");
    await act(async () => { fireEvent.keyDown(box, { key: "Enter" }); });
    expect(send).toHaveBeenCalledWith("[node: slides]\nour roadmap", []);
    expect(box.value).toBe("our roadmap");
    expect(screen.getByTestId("node-request-chip")).toBeTruthy();

    type("");
    fireEvent.keyDown(box, { key: "Backspace" });
    expect(screen.queryByTestId("node-request-chip")).toBeNull();
  });

  it("offers no list for a slash, which this box sends as text", () => {
    renderComposer();
    type("/");
    expect(screen.queryByTestId("composer-typeahead")).toBeNull();
  });
});

describe("pre-send no-provider notice", () => {
  it("shows a Connect an AI banner before sending when catalog has no connected provider", () => {
    useEventStore.setState({ activeSection: "chats" });
    useAgentChatStore.setState({
      catalog: {
        providers: [
          {
            id: "claude-api",
            label: "Claude",
            family: "claude",
            runner: "api",
            models_source: "live",
            curated_models: [],
            default_model: "claude-sonnet-4-6",
            effort_levels: [],
            api_key_set: false,
          },
          {
            id: "ollama",
            label: "Ollama",
            family: "ollama",
            runner: "brain",
            models_source: "live",
            curated_models: [],
            default_model: "",
            effort_levels: [],
            keyless: true,
          },
        ],
        default_provider: "claude-api",
        default_model: "claude-sonnet-4-6",
        default_effort: "medium",
        default_permission_mode: "ask",
      } as never,
      draft: {
        ...useAgentChatStore.getState().draft,
        provider: "claude-api",
        model: "claude-sonnet-4-6",
      },
      connections: [],
    });
    renderComposer();
    expect(screen.getByTestId("dodaios-composer-no-provider")).toBeTruthy();
    fireEvent.click(screen.getByTestId("dodaios-composer-connect-ai"));
    expect(useEventStore.getState().activeSection).toBe("apikeys");
  });
});
