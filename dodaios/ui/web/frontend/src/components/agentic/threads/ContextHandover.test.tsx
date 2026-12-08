import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { AgentChatCatalog, AgentChatSession } from "@/lib/agentChatApi";
import type { ComposerDraft, ProviderOption } from "@/store/agentChat";
import type { Timeline, TimelineItem } from "@/components/agentchat/reduce";

const handoverApi = {
  handoverAgentChatSession: vi.fn(),
};

let useIdeThreadsStore: typeof import("@/store/ideThreads").useIdeThreadsStore;
let AgentModelPicker: typeof import("./ThreadPickers").AgentModelPicker;
let ThreadComposer: typeof import("./ThreadComposer").ThreadComposer;
let ThreadHandoverChip: typeof import("./ThreadHandoverChip").ThreadHandoverChip;
let ContextHandoverDialog: typeof import("./ContextHandoverDialog").ContextHandoverDialog;
let ThreadTimeline: typeof import("./ThreadTimeline").ThreadTimeline;
let useThreadChatStore: typeof import("./threadModel").useThreadChatStore;
let CONTEXT_HANDOVER_KIND: typeof import("@/components/agentchat/contextHandover").CONTEXT_HANDOVER_KIND;
let DEFAULT_HANDOVER_CONTINUE_PROMPT: typeof import("@/components/agentchat/contextHandover").DEFAULT_HANDOVER_CONTINUE_PROMPT;
let EMPTY_TIMELINE: typeof import("@/components/agentchat/reduce").EMPTY_TIMELINE;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/lib/threadSessionsApi", async (importOriginal) => ({
    ...(await importOriginal<typeof import("@/lib/threadSessionsApi")>()),
    ...handoverApi,
  }));
  ({ useIdeThreadsStore } = await import("@/store/ideThreads"));
  ({ AgentModelPicker } = await import("./ThreadPickers"));
  ({ ThreadComposer } = await import("./ThreadComposer"));
  ({ ThreadHandoverChip } = await import("./ThreadHandoverChip"));
  ({ ContextHandoverDialog } = await import("./ContextHandoverDialog"));
  ({ ThreadTimeline } = await import("./ThreadTimeline"));
  ({ useThreadChatStore } = await import("./threadModel"));
  ({ CONTEXT_HANDOVER_KIND, DEFAULT_HANDOVER_CONTINUE_PROMPT } = await import("@/components/agentchat/contextHandover"));
  ({ EMPTY_TIMELINE } = await import("@/components/agentchat/reduce"));
});

afterAll(() => {
  vi.doUnmock("@/lib/threadSessionsApi");
  vi.resetModules();
});

const PROVIDERS = [
  {
    id: "claude-api",
    label: "Anthropic Claude",
    family: "anthropic",
    runner: "claude-cli",
    agent: "claude",
    models_source: "curated",
    curated_models: [{ id: "claude-fable-5-2", label: "Claude Fable 5.2" }],
    default_model: "claude-fable-5-2",
    keyless: false,
    native_resume: true,
    effort_levels: ["low", "high"],
    default_effort: "high",
    permission_modes: [{ id: "default", label: "Ask first", description: "" }],
    default_permission_mode: "default",
    cli_installed: true,
    connected: true,
  },
  {
    id: "antigravity",
    label: "Antigravity",
    family: "antigravity",
    runner: "agy-cli",
    agent: "antigravity",
    models_source: "curated",
    curated_models: [{ id: "gemini-4-neon", label: "Gemini 4 Neon" }],
    default_model: "gemini-4-neon",
    keyless: false,
    native_resume: true,
    effort_levels: ["low", "high", "xhigh"],
    default_effort: "high",
    permission_modes: [{ id: "default", label: "Ask first", description: "" }],
    default_permission_mode: "default",
    cli_installed: true,
    connected: true,
  },
] as unknown as ProviderOption[];

const SESSION: AgentChatSession = {
  session_id: "s-claude",
  title: "Auth refactor",
  provider: "claude-api",
  model: "claude-fable-5-2",
  effort: "high",
  cwd: "/repo",
  permission_mode: "default",
  surface: "agent",
  vendor_session: "claude-conv-1",
  created_ms: 1,
  updated_ms: 2,
  message_count: 2,
  preview: "",
  running: false,
};

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  Element.prototype.scrollIntoView ??= () => {};
  handoverApi.handoverAgentChatSession.mockReset();
  useThreadChatStore.setState({
    catalog: {
      providers: PROVIDERS,
      default_cwd: "/repo",
      shell: "bash",
      selection: null,
      context_handover: true,
    } as AgentChatCatalog,
    connections: [],
    liveModels: {},
    sessions: [SESSION],
    activeSessionId: SESSION.session_id,
    activeSession: SESSION,
    loadSessions: vi.fn(async () => undefined),
    refreshCatalog: vi.fn(),
    loadModels: vi.fn(async () => undefined),
  } as never);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Context handover UI", () => {
  it("allows picking another connected agent with a context handover hint when idle", () => {
    const onPick = vi.fn();
    render(
      <AgentModelPicker
        providers={PROVIDERS}
        liveModels={{}}
        draft={{ provider: "claude-api", model: "claude-fable-5-2" } as ComposerDraft}
        lockedProvider={null}
        handoverFrom="claude-api"
        onPick={onPick}
      />,
    );
    fireEvent.click(screen.getByTestId("thread-model-picker"));
    fireEvent.click(screen.getByTestId("composer-model-rail-antigravity"));
    const option = screen.getByRole("option", { name: /Gemini 4 Neon/ });
    expect(option.textContent).toContain("context handover");
    fireEvent.click(option);
    expect(onPick).toHaveBeenCalledWith("antigravity", "gemini-4-neon");
  });

  it("submits ContextHandoverDialog for new_thread and opens the handed-over thread", async () => {
    const openThread = vi.spyOn(useIdeThreadsStore.getState(), "openThread").mockImplementation(() => {});
    const onOpenChange = vi.fn();
    handoverApi.handoverAgentChatSession.mockResolvedValue({
      ...SESSION,
      session_id: "s-agy",
      provider: "antigravity",
      model: "gemini-4-neon",
      vendor_session: "",
      turn_id: "turn-9",
    });

    render(
      <ContextHandoverDialog
        open
        onOpenChange={onOpenChange}
        session={SESSION}
        projectId="p1"
        title="Auth refactor"
        folder="/repo"
      />,
    );

    fireEvent.click(screen.getByTestId("handover-mode-new_thread"));
    fireEvent.change(screen.getByTestId("handover-prompt-input"), {
      target: { value: "Write the missing integration tests" },
    });
    fireEvent.click(screen.getByTestId("handover-submit-continue"));

    await waitFor(() => expect(handoverApi.handoverAgentChatSession).toHaveBeenCalledTimes(1));
    expect(handoverApi.handoverAgentChatSession).toHaveBeenCalledWith(
      "s-claude",
      expect.objectContaining({
        provider: "antigravity",
        model: "gemini-4-neon",
        mode: "new_thread",
        prompt: "Write the missing integration tests",
        send_now: true,
      }),
    );
    await waitFor(() => expect(openThread).toHaveBeenCalledWith("s-agy", "p1"));
    expect(onOpenChange).toHaveBeenCalledWith(false);
    openThread.mockRestore();
  });

  it("renders a context_handover notice divider in ThreadTimeline", () => {
    const items: TimelineItem[] = [
      {
        type: "notice",
        id: "n-ho",
        kind: CONTEXT_HANDOVER_KIND,
        text: "Context handed over",
        agentName: "",
        agentId: "",
        status: "",
        tsMs: 1000,
        data: {
          reason: "provider_switch",
          from_label: "Claude Fable 5.2",
          to_label: "Gemini 4 Neon",
          turns_included: 3,
          turns_total: 3,
          omitted_turns: 0,
          estimated_tokens: 2100,
        },
        resolved: "",
      },
    ];
    render(<ThreadTimeline items={items} sessionId="s1" bottomInset={0} />);
    const notice = screen.getByTestId("context-handover-notice");
    expect(notice.textContent).toContain("Claude Fable 5.2");
    expect(notice.textContent).toContain("Gemini 4 Neon");
  });

  it("opens the handover popover from the composer action button and hands over to another model/thread", async () => {
    const openThread = vi.spyOn(useIdeThreadsStore.getState(), "openThread").mockImplementation(() => {});
    handoverApi.handoverAgentChatSession.mockResolvedValue({
      ...SESSION,
      session_id: "s-agy-chip",
      provider: "antigravity",
      model: "gemini-4-neon",
      vendor_session: "",
      turn_id: "turn-12",
    });

    render(
      <ThreadHandoverChip
        session={SESSION}
        projectId="p1"
        title="Auth refactor"
        folder="/repo"
        timeline={EMPTY_TIMELINE}
        locked={false}
      />,
    );

    const chip = screen.getByTestId("thread-handover-chip");
    expect(chip.getAttribute("aria-label")).toBe("Hand over context");
    fireEvent.click(chip);

    expect(screen.getByTestId("thread-handover-popover")).toBeTruthy();
    fireEvent.click(screen.getByTestId("handover-agent-antigravity"));
    fireEvent.click(screen.getByRole("option", { name: /Gemini 4 Neon/ }));
    fireEvent.click(screen.getByTestId("handover-chip-mode-new_thread"));
    fireEvent.click(screen.getByTestId("handover-chip-worktree"));
    fireEvent.change(screen.getByTestId("handover-chip-prompt"), {
      target: { value: "Finish the composer button" },
    });
    fireEvent.click(screen.getByTestId("handover-chip-continue"));

    await waitFor(() => expect(handoverApi.handoverAgentChatSession).toHaveBeenCalledTimes(1));
    expect(handoverApi.handoverAgentChatSession).toHaveBeenCalledWith(
      "s-claude",
      expect.objectContaining({
        provider: "antigravity",
        model: "gemini-4-neon",
        mode: "new_thread",
        worktree: true,
        prompt: "Finish the composer button",
        send_now: true,
      }),
    );
    await waitFor(() => expect(openThread).toHaveBeenCalledWith("s-agy-chip", "p1"));
    openThread.mockRestore();
  });

  it("places the handover button and armed Continue pill beside the microphone in ThreadComposer", async () => {
    const send = vi.fn(async () => "sent" as const);
    const switched: AgentChatSession = {
      ...SESSION,
      provider: "antigravity",
      model: "gemini-4-neon",
      vendor_session: "",
    };
    const timeline = {
      ...EMPTY_TIMELINE,
      items: [
        {
          type: "turn" as const,
          id: "t1",
          turnId: "t1",
          prompt: "Refactor auth",
          provider: "claude-api",
          model: "claude-fable-5-2",
          effort: "high",
          blocks: [],
          reply: "Done with step 1",
          done: true,
          startedMs: 1,
          endedMs: 2,
        },
      ],
    } as unknown as Timeline;
    useThreadChatStore.setState({
      activeSessionId: switched.session_id,
      activeSession: switched,
      sessions: [switched],
      draft: {
        provider: "antigravity",
        model: "gemini-4-neon",
        accountId: "",
        effort: "high",
        speed: "",
        permissionMode: "default",
        buildMode: "default",
        cwd: "/repo",
        computerId: "",
      },
      timeline,
      busy: false,
      lastError: "",
      send,
    } as never);

    render(
      <ThreadComposer
        threadKey={switched.session_id}
        prepareDraft={async () => "/repo"}
        autoFocusNonce={0}
        handover={
          <ThreadHandoverChip
            session={switched}
            projectId="p1"
            title="Auth refactor"
            folder="/repo"
            timeline={timeline}
            locked={false}
          />
        }
      />,
    );

    expect(screen.queryByTestId("thread-handover-ready")).toBeNull();
    const chip = screen.getByTestId("thread-handover-chip");
    const mic = screen.getByTestId("dictation-button");
    expect(chip.getAttribute("title")).toContain("Gemini 4 Neon");
    expect(chip.closest("div")?.parentElement?.contains(mic)).toBe(true);
    fireEvent.click(screen.getByTestId("thread-handover-continue"));
    await waitFor(() => expect(send).toHaveBeenCalledTimes(1));
    expect(send).toHaveBeenCalledWith(DEFAULT_HANDOVER_CONTINUE_PROMPT, []);
  });
});
