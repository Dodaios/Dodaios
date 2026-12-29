import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { TimelineItem, TurnBlock, TurnItem } from "@/components/agentchat/reduce";
import type { AgentChatCatalog, AgentChatSession } from "@/lib/agentChatApi";
import type { IdeProject } from "@/lib/agenticIdeApi";
import { useEventStore } from "@/store/events";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useThreadSubagentsStore } from "@/store/threadSubagents";
import { SideChatTab } from "../sidePanel/chat/SideChatTab";
import { useSideChatStore } from "../sidePanel/chat/sideChatStore";

const api = vi.hoisted(() => ({
  fetchAgentChatCatalog: vi.fn(),
  fetchAgentConnections: vi.fn(),
  fetchProviderHealth: vi.fn(),
  fetchAgentChatSessions: vi.fn(),
  createAgentChatSession: vi.fn(),
  sendAgentChatMessage: vi.fn(),
  patchAgentChatSession: vi.fn(),
  searchAgentChatSessions: vi.fn(),
  sendQueuedNow: vi.fn(),
  editQueuedMessage: vi.fn(),
  fetchAgentChatQueue: vi.fn(),
  fetchTypeahead: vi.fn(),
  dismissAside: vi.fn(),
}));
vi.mock("@/lib/agentChatApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/agentChatApi")>()),
  ...api,
}));
vi.mock("@/lib/teamThreadsApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/teamThreadsApi")>()),
  useTeamThreads: () => ({ data: [] }),
}));
vi.mock("@/lib/gitApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/gitApi")>()),
  inspectGit: vi.fn().mockResolvedValue({ is_repo: false, branches: [], changes: [], remotes: [] }),
  prepareGit: vi.fn(),
}));
vi.mock("@/lib/chatLibraryApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/chatLibraryApi")>()),
  fetchProjectLaunchers: vi.fn().mockResolvedValue({ file_manager: true, editors: [], remote_url: null, remote_label: null }),
}));

import { ThreadView } from "./ThreadView";
import { useThreadChatStore } from "./threadModel";
import { SIDE_CHAT_QUOTE_KEY, useComposerQuotesStore } from "./threadQuotes";

class FakeSocket {
  onopen: (() => void) | null = null;
  onmessage: ((msg: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;
  close() {}
}

const CATALOG: AgentChatCatalog = {
  default_cwd: "/repo",
  shell: "bash",
  selection: null,
  providers: [{
    id: "codex-api",
    label: "Codex",
    family: "openai",
    runner: "codex-cli",
    agent: "codex",
    models_source: "curated",
    curated_models: [{ id: "gpt-5", label: "GPT-5" }],
    default_model: "gpt-5",
    keyless: false,
    native_resume: true,
    effort_levels: ["medium"],
    default_effort: "medium",
    permission_modes: [{ id: "default", label: "Ask first", description: "" }],
    default_permission_mode: "default",
    cli_installed: true,
    subagent_discovery: false,
    typeahead: [],
  }],
} as AgentChatCatalog;

const PROJECT = {
  id: "p1",
  path: "/repo",
  name: "App",
  color: null,
  pinned: false,
  archived: false,
  scratch: false,
  created_at: 0,
  last_opened_at: 0,
  exists: true,
  chats: 1,
  workspaces: [],
} as IdeProject;

const SESSION: AgentChatSession = {
  session_id: "s1",
  title: "Investigate hook error",
  provider: "codex-api",
  model: "gpt-5",
  effort: "medium",
  cwd: "/repo",
  permission_mode: "default",
  surface: "agent",
  vendor_session: null,
  created_ms: 1,
  updated_ms: 2,
  message_count: 1,
  preview: "",
};

const LONG_TRACE =
  "A hook blocked the turn from ending nine consecutive times while checking stop_hook_active and overriding the loop cap to allow completion safely.";

function makeTurn(blocks: TurnBlock[]): TurnItem {
  return {
    type: "turn",
    id: "t1",
    provider: "codex-api",
    model: "gpt-5",
    effort: "medium",
    runner: "codex-cli",
    status: "done",
    blocks,
    startedMs: 1,
    durationMs: 4000,
    usage: null,
    liveUsage: null,
    costUsd: null,
    error: null,
  };
}

function selectElement(element: HTMLElement) {
  const range = document.createRange();
  range.selectNodeContents(element);
  const selection = window.getSelection();
  selection?.removeAllRanges();
  selection?.addRange(range);
  act(() => {
    document.dispatchEvent(new Event("selectionchange"));
  });
}

beforeEach(() => {
  localStorage.clear();
  useThreadChatStore.setState({ outbox: [] });
  vi.stubGlobal("WebSocket", FakeSocket);
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  Element.prototype.scrollIntoView ??= () => {};
  useComposerQuotesStore.setState({ byTarget: {}, focusNonce: {} });
  useIdeSidePanelStore.setState({ open: false, tabs: [], active: "agents", layout: null, focusedPane: null });
  useEventStore.getState().resetDictation();
  useIdeProjectsStore.setState({ projects: [PROJECT], activeWorkspaceId: null });
  useIdeThreadsStore.setState({
    layout: "threads",
    selection: { projectId: "p1", sessionId: "s1" },
    projectOf: { s1: "p1" },
    seen: {},
    archived: {},
    focusNonce: 0,
  });
  useThreadSubagentsStore.setState({ sessionId: null, rows: [], open: null });
  api.fetchAgentChatCatalog.mockReset().mockResolvedValue(CATALOG);
  api.fetchAgentConnections.mockReset().mockResolvedValue([]);
  api.fetchProviderHealth.mockReset().mockResolvedValue([]);
  api.fetchAgentChatSessions.mockReset().mockResolvedValue([SESSION]);
  api.sendAgentChatMessage.mockReset().mockResolvedValue({ turn_id: "t2" });
  api.fetchAgentChatQueue.mockReset().mockResolvedValue({ queued: [], paused: false });
  api.fetchTypeahead.mockReset().mockResolvedValue({ trigger: "/", items: [], truncated: false });

  const items: TimelineItem[] = [
    makeTurn([
      { kind: "reasoning", id: "r1", text: LONG_TRACE, durationMs: 2000, live: false, startedMs: 1 },
      { kind: "text", id: "a1", text: "Completed the investigation." },
    ]),
  ];
  useThreadChatStore.setState({
    catalog: CATALOG,
    catalogStale: false,
    connections: [],
    sessions: [SESSION],
    activeSessionId: "s1",
    activeSession: SESSION,
    draft: { provider: "codex-api", model: "gpt-5", effort: "medium", permissionMode: "default", buildMode: "default", cwd: "/repo" },
    timeline: { items, pendingApprovals: [], lastSeq: 1, sessionPatch: null },
    busy: false,
    lastError: null,
  } as never);
});

afterEach(() => {
  window.getSelection()?.removeAllRanges();
  cleanup();
  vi.unstubAllGlobals();
});

describe("Agentic IDE reasoning trace selection -> Quote & Ask in side chat", () => {
  it("quotes a selected reasoning trace as a compact chip in ThreadComposer and sends the full text", async () => {
    render(<ThreadView onScreen />);
    // Open the folded turn work log and expand the reasoning trace.
    fireEvent.click(screen.getByTestId("thread-worked-for"));
    const sentenceButton = screen.getByTestId("thread-thought-sentence").querySelector("button")!;
    fireEvent.click(sentenceButton);

    const traceParagraph = screen.getByText(LONG_TRACE);
    selectElement(traceParagraph);

    expect(screen.getByTestId("selection-action-bar")).toBeTruthy();
    fireEvent.click(screen.getByTestId("selection-quote"));

    // The chip is compact and truncated, leaving the textarea clean.
    const chip = screen.getByTestId("composer-quote");
    expect(chip.textContent).toContain("…");
    expect(chip.textContent).not.toContain("completion safely");
    const box = screen.getByTestId("thread-composer-input") as HTMLTextAreaElement;
    expect(box.value).toBe("");

    // Expanding the chip reveals the full passage before sending.
    fireEvent.click(screen.getByTestId("composer-quote-toggle"));
    expect(screen.getByTestId("composer-quote-full").textContent).toBe(LONG_TRACE);

    fireEvent.change(box, { target: { value: "Explain this cap" } });
    await act(async () => {
      fireEvent.keyDown(box, { key: "Enter" });
    });

    await waitFor(() => expect(api.sendAgentChatMessage).toHaveBeenCalled());
    expect(api.sendAgentChatMessage.mock.calls[0][1]).toBe(`> ${LONG_TRACE}\n\nExplain this cap`);
    expect(screen.queryByTestId("composer-quotes")).toBeNull();
  });

  it("opens the IDE Side Chat tab with the selected passage staged and sends it from SideChatTab", async () => {
    const sideSend = vi.fn(async () => "sent" as const);
    useSideChatStore.setState({
      catalog: {
        providers: [{
          id: "fake",
          label: "Fake",
          family: "fake",
          runner: "api",
          models_source: "curated",
          curated_models: [{ id: "m1", label: "Model One" }],
          default_model: "m1",
          keyless: true,
          effort_levels: [],
          default_effort: "",
          permission_modes: [],
          default_permission_mode: "",
          cli_installed: null,
        }],
        default_cwd: "",
        shell: "",
        selection: null,
      },
      catalogStale: false,
      connections: [],
      draft: { provider: "fake", model: "m1", effort: "", permissionMode: "", buildMode: "", cwd: "" },
      timeline: { items: [], pendingApprovals: [], lastSeq: 0, sessionPatch: null },
      sessions: [],
      activeSessionId: null,
      busy: false,
      lastError: null,
      catalogError: null,
      send: sideSend,
      cancel: vi.fn(async () => undefined),
      loadCatalog: vi.fn(async () => undefined),
      loadSessions: vi.fn(async () => undefined),
      setDraft: vi.fn(async () => undefined),
    } as never);

    render(
      <>
        <ThreadView onScreen />
        <SideChatTab />
      </>,
    );

    const answer = screen.getByText("Completed the investigation.");
    selectElement(answer);

    fireEvent.click(screen.getByTestId("selection-ask-side-chat"));

    // Side panel opens on the Chat tab with the quote staged in SideChatTab.
    expect(useIdeSidePanelStore.getState().open).toBe(true);
    expect(useIdeSidePanelStore.getState().active).toBe("chat");
    expect(useComposerQuotesStore.getState().byTarget[SIDE_CHAT_QUOTE_KEY]).toHaveLength(1);

    const sideInput = screen.getByTestId("side-chat-input") as HTMLTextAreaElement;
    expect(sideInput.value).toBe("");
    fireEvent.change(sideInput, { target: { value: "Summarize what changed" } });
    fireEvent.keyDown(sideInput, { key: "Enter" });

    await waitFor(() => expect(sideSend).toHaveBeenCalledWith("> Completed the investigation.\n\nSummarize what changed", []));
    expect(useComposerQuotesStore.getState().byTarget[SIDE_CHAT_QUOTE_KEY]).toBeUndefined();
  });

  it("restores staged quotes when SideChatTab send fails", async () => {
    const sideSend = vi.fn(async () => "failed" as const);
    useSideChatStore.setState({
      catalog: {
        providers: [{
          id: "fake",
          label: "Fake",
          family: "fake",
          runner: "api",
          models_source: "curated",
          curated_models: [{ id: "m1", label: "Model One" }],
          default_model: "m1",
          keyless: true,
          effort_levels: [],
          default_effort: "",
          permission_modes: [],
          default_permission_mode: "",
          cli_installed: null,
        }],
        default_cwd: "",
        shell: "",
        selection: null,
      },
      catalogStale: false,
      connections: [],
      draft: { provider: "fake", model: "m1", effort: "", permissionMode: "", buildMode: "", cwd: "" },
      timeline: { items: [], pendingApprovals: [], lastSeq: 0, sessionPatch: null },
      sessions: [],
      activeSessionId: null,
      busy: false,
      lastError: null,
      catalogError: null,
      send: sideSend,
      cancel: vi.fn(async () => undefined),
      loadCatalog: vi.fn(async () => undefined),
      loadSessions: vi.fn(async () => undefined),
      setDraft: vi.fn(async () => undefined),
    } as never);

    useComposerQuotesStore.getState().addQuote(SIDE_CHAT_QUOTE_KEY, "retryable snippet");
    render(<SideChatTab />);

    const sideInput = screen.getByTestId("side-chat-input") as HTMLTextAreaElement;
    fireEvent.change(sideInput, { target: { value: "help" } });
    fireEvent.click(screen.getByTestId("side-chat-send"));

    await waitFor(() => expect(sideSend).toHaveBeenCalled());
    await waitFor(() => expect(sideInput.value).toBe("help"));
    expect(screen.getByTestId("composer-quote").textContent).toContain("retryable snippet");
  });

  it("quotes selected code snippets, supports chip removal, and restores quotes on failed thread send", async () => {
    const longSentQuote = `${LONG_TRACE} Additional diagnostic context about the retry boundary and hook exit policy.`;
    const items: TimelineItem[] = [
      makeTurn([
        { kind: "text", id: "code1", text: "Check this snippet:\n\n```ts\nconst limit = 9;\n```" },
      ]),
      { type: "user", id: "u-quoted", text: `> ${longSentQuote}\n\nWhat caused this?`, tsMs: 2, attachments: [] },
    ];
    useThreadChatStore.setState({
      timeline: { items, pendingApprovals: [], lastSeq: 2, sessionPatch: null },
    } as never);

    api.sendAgentChatMessage.mockRejectedValueOnce(new Error("offline"));
    render(<ThreadView onScreen />);

    // Sent quoted message renders with SentQuoteBlocks cleanly above the body and expands on click.
    const sentQuote = screen.getByTestId("sent-quote");
    expect(sentQuote.textContent).toContain("…");
    expect(sentQuote.textContent).not.toContain("hook exit policy");
    fireEvent.click(sentQuote.querySelector("button")!);
    expect(sentQuote.textContent).toContain("hook exit policy");
    expect(screen.getByText("What caused this?")).toBeTruthy();

    // Selecting code inside the answer shows Quote and attaches a compact chip.
    const codeNode = screen.getByText("const limit = 9;");
    selectElement(codeNode);
    fireEvent.click(screen.getByTestId("selection-quote"));
    expect(screen.getByTestId("composer-quote").textContent).toContain("const limit = 9;");

    // Removing the chip clears the strip.
    fireEvent.click(screen.getByTestId("composer-quote-remove"));
    expect(screen.queryByTestId("composer-quotes")).toBeNull();

    // Re-quoting and failing a send brings both the quote chip and typed text back.
    selectElement(codeNode);
    fireEvent.click(screen.getByTestId("selection-quote"));
    const box = screen.getByTestId("thread-composer-input") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "raise this limit" } });
    await act(async () => {
      fireEvent.keyDown(box, { key: "Enter" });
    });

    await waitFor(() => expect(api.sendAgentChatMessage).toHaveBeenCalled());
    await waitFor(() => expect(box.value).toBe("raise this limit"));
    expect(screen.getByTestId("composer-quote").textContent).toContain("const limit = 9;");
  });

  it("offers only Quote (never Ask in side chat) when selecting inside SideChatTab itself", () => {
    useSideChatStore.setState({
      catalog: {
        providers: [{
          id: "fake",
          label: "Fake",
          family: "fake",
          runner: "api",
          models_source: "curated",
          curated_models: [{ id: "m1", label: "Model One" }],
          default_model: "m1",
          keyless: true,
          effort_levels: [],
          default_effort: "",
          permission_modes: [],
          default_permission_mode: "",
          cli_installed: null,
        }],
        default_cwd: "",
        shell: "",
        selection: null,
      },
      catalogStale: false,
      connections: [],
      draft: { provider: "fake", model: "m1", effort: "", permissionMode: "", buildMode: "", cwd: "" },
      timeline: {
        items: [{
          type: "turn",
          id: "st1",
          provider: "fake",
          model: "m1",
          effort: "",
          runner: "api",
          status: "done",
          blocks: [{ kind: "text", id: "sa1", text: "Side chat answer line." }],
          startedMs: 1,
          durationMs: 500,
          usage: null,
          liveUsage: null,
          costUsd: null,
          error: null,
        }],
        pendingApprovals: [],
        lastSeq: 1,
        sessionPatch: null,
      },
      sessions: [],
      activeSessionId: "side-1",
      busy: false,
      lastError: null,
      catalogError: null,
      send: vi.fn(async () => "sent" as const),
      cancel: vi.fn(async () => undefined),
      loadCatalog: vi.fn(async () => undefined),
      loadSessions: vi.fn(async () => undefined),
      setDraft: vi.fn(async () => undefined),
    } as never);

    render(<SideChatTab />);
    selectElement(screen.getByText("Side chat answer line."));

    expect(screen.getByTestId("selection-quote")).toBeTruthy();
    expect(screen.queryByTestId("selection-ask-side-chat")).toBeNull();

    fireEvent.click(screen.getByTestId("selection-quote"));
    expect(screen.getByTestId("composer-quote").textContent).toContain("Side chat answer line.");
  });
});
