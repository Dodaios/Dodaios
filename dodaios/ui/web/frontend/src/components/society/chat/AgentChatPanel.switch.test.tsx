import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, expect, it, vi } from "vitest";

import type { Timeline, UserItem } from "@/components/agentchat/reduce";
import type { SocietyAgent } from "../data";
import type { AgentChatEvent, AgentChatSession } from "@/lib/agentChatApi";
import type { ChatAttachment } from "@/lib/agentChatApi";

const attachmentState = {
  current: [] as ChatAttachment[],
  clear: vi.fn(),
  restore: vi.fn(),
};

const toggleCall = vi.fn(async () => undefined);

let useTranscriptViewStore: typeof import("./useTranscriptView").useTranscriptViewStore;
let EMPTY_TIMELINE: typeof import("@/components/agentchat/reduce").EMPTY_TIMELINE;
let reduceEvents: typeof import("@/components/agentchat/reduce").reduceEvents;
let AgentChatPanel: typeof import("./AgentChatPanel").AgentChatPanel;
let UserBubble: typeof import("./AgentChatPanel").UserBubble;
let itemsForOpenSession: typeof import("./AgentChatPanel").itemsForOpenSession;
let useSocietyChatStore: typeof import("./AgentChatPanel").useSocietyChatStore;
let setJarvisCardMode: typeof import("./AgentChatPanel").setJarvisCardMode;
let useAgentChatStore: typeof import("@/store/agentChat").useAgentChatStore;
let useEventStore: typeof import("@/store/events").useEventStore;
let useHomeStore: typeof import("@/store/home").useHomeStore;
let DodaiosHistoryRail: typeof import("./DodaiosHistoryRail").DodaiosHistoryRail;
let useRoutineNavigation: typeof import("./routineNavigation").useRoutineNavigation;
let cardData: typeof import("../cardData");

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/i18n", () => ({ useT: () => (key: string) => key, fill: (text: string) => text, useUiLanguage: () => "en", useI18nStore: { getState: () => ({ ui: "en" }) } }));
  vi.doMock("./AgentModelPicker", () => ({ AgentModelPicker: () => null }));
  vi.doMock("@/components/home/VoiceComposer", () => ({ VoiceComposer: ({ onExit }: { onExit?: () => void }) => (
    <div data-testid="voice-composer">{onExit ? <button type="button" data-testid="voice-mode-exit" onClick={onExit} /> : null}</div>
  ) }));
  vi.doMock("@/components/home/Greeting", () => ({ Greeting: () => <div>Greeting</div> }));
  vi.doMock("@/components/agentic/useVoiceCall", () => ({
    useVoiceCall: () => ({ active: false, connecting: false, busy: false, toggleCall }),
  }));
  vi.doMock("@/hooks/useVoiceReadiness", () => ({ useVoiceReadiness: () => ({ connected: true, warming: false }) }));
  vi.doMock("@/hooks/useWakeWord", () => ({ useWakeWord: () => ({ config: { phrase: "Hey Jarvis" } }) }));
  vi.doMock("../data", async (original) => ({
    ...(await original<typeof import("../data")>()),
    useSocietyCapabilities: () => ({ isLoading: false, data: [] }),
  }));
  vi.doMock("@/components/agentchat/useComposerDictation", () => ({
    useComposerDictation: () => ({ dictating: false, stop() {}, toggle() {} }),
  }));
  vi.doMock("@/components/agentchat/DictationButton", () => ({ DictationButton: () => null }));
  vi.doMock("@/components/agentchat/useChatAttachments", async (importOriginal) => ({
    // The pure helpers (attachmentMedia, ...) stay real; only the hook is scripted.
    ...(await importOriginal<typeof import("@/components/agentchat/useChatAttachments")>()),
    restoreHeldFiles: (_owner: object, _key: string, files: { attachments: ChatAttachment[] }) => {
      attachmentState.current = files.attachments;
      attachmentState.restore(files);
    },
    useChatAttachments: () => ({
      attachments: attachmentState.current,
      analyzing: 0,
      dragging: false,
      dragHandlers: {},
      clear: attachmentState.clear,
      take: () => { const attachments = attachmentState.current; attachmentState.clear(); return { attachments, previews: {} }; },
      restore: (files: { attachments: ChatAttachment[] }) => { attachmentState.current = files.attachments; attachmentState.restore(files); },
      remove() {},
      attachFiles() {},
    }),
  }));

  ({ useTranscriptViewStore } = await import("./useTranscriptView"));
  ({ EMPTY_TIMELINE, reduceEvents } = await import("@/components/agentchat/reduce"));
  ({ AgentChatPanel, UserBubble, itemsForOpenSession, useSocietyChatStore, setJarvisCardMode } = await import("./AgentChatPanel"));
  ({ useAgentChatStore } = await import("@/store/agentChat"));
  ({ useEventStore } = await import("@/store/events"));
  ({ useHomeStore } = await import("@/store/home"));
  ({ DodaiosHistoryRail } = await import("./DodaiosHistoryRail"));
  ({ useRoutineNavigation } = await import("./routineNavigation"));
  cardData = await import("../cardData");
});

afterAll(() => {
  useAgentChatStore?.getState().disconnect();
  useAgentChatStore?.setState({ catalog: null, connections: [] });
  useSocietyChatStore?.getState().disconnect();
  useSocietyChatStore?.setState({ catalog: null, connections: [] });
  vi.doUnmock("@/i18n");
  vi.doUnmock("./AgentModelPicker");
  vi.doUnmock("@/components/home/VoiceComposer");
  vi.doUnmock("@/components/home/Greeting");
  vi.doUnmock("@/components/agentic/useVoiceCall");
  vi.doUnmock("@/hooks/useVoiceReadiness");
  vi.doUnmock("@/hooks/useWakeWord");
  vi.doUnmock("../data");
  vi.doUnmock("@/components/agentchat/useComposerDictation");
  vi.doUnmock("@/components/agentchat/DictationButton");
  vi.doUnmock("@/components/agentchat/useChatAttachments");
  vi.resetModules();
});

class FakeSocket {
  onopen: (() => void) | null = null;
  onmessage: ((msg: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;
  close() {}
}

function agent(over: Partial<SocietyAgent> & Pick<SocietyAgent, "agentId" | "name">): SocietyAgent {
  return {
    title: "",
    description: "",
    tier: "specialist",
    provider: "openai",
    providerLabel: "OpenAI",
    model: "gpt",
    effort: "medium",
    figure: null,
    palette: { primary: "#000", secondary: "#000", accent: "#000" },
    grantMode: "all",
    toolGrants: [],
    focus: [],
    denies: [],
    approvalRules: { requireApproval: [], alwaysAllow: [] },
    permissionCeiling: "ask",
    dailyBudgetUsd: 0,
    checkpoint: "idle",
    state: "idle",
    lifecycle: "active",
    createdMs: 0,
    maxConcurrentRuns: 1,
    workspaceDir: "",
    wikiNamespace: "",
    chatSessionId: `society:${over.agentId}`,
    routines: [],
    stats: { runs: 0, totalCostUsd: 0, spentTodayUsd: 0, lastActiveMs: null },
    ...over,
  };
}

function timelineWith(text: string): Timeline {
  const item: UserItem = { type: "user", id: text, tsMs: 1, text, attachments: [] };
  return { ...EMPTY_TIMELINE, items: [item], lastSeq: 1 };
}

let seq = 0;
function ev(kind: string, payload: Record<string, unknown>): AgentChatEvent {
  seq += 1;
  return { seq, ts_ms: seq, kind, payload };
}

function reasoningTurn(): Timeline {
  return reduceEvents(EMPTY_TIMELINE, [
    ev("user_message", { text: "go" }),
    ev("turn_started", { turn_id: "t-live", provider: "openai", model: "gpt", effort: "", runner: "api" }),
    ev("reasoning_started", { turn_id: "t-live", message_id: "m1" }),
  ]);
}

const visual = agent({ agentId: "visual-qa", name: "Visual QA" });
const gmail = agent({ agentId: "gmail-agent", name: "Gmail Agent" });
const originalScrollIntoView = Element.prototype.scrollIntoView;

beforeEach(() => {
  attachmentState.current = [];
  attachmentState.clear.mockClear();
  attachmentState.restore.mockClear();
  useRoutineNavigation.getState().close();
  seq = 0;
  useTranscriptViewStore.setState({ boundaries: {} });
  useHomeStore.setState({ transcript: [], liveReply: "", jarvisCardMode: "voice", freshVoicePending: false });
  useEventStore.setState({ activeKind: "text", activeThreadId: null, messages: [], voiceState: "idle" });
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  Element.prototype.scrollIntoView = vi.fn();
  vi.stubGlobal("WebSocket", FakeSocket);
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify({ providers: [], sessions: [], mapping: [], events: [] }), { status: 200 })),
  );
  useAgentChatStore.getState().disconnect();
  useSocietyChatStore.getState().disconnect();
  useSocietyChatStore.setState({
    activeSessionId: null,
    activeSession: null,
    timeline: EMPTY_TIMELINE,
    busy: false,
    lastError: null,
    sessions: [],
  });
});
afterEach(() => {
  cleanup();
  Element.prototype.scrollIntoView = originalScrollIntoView;
  useAgentChatStore.getState().disconnect();
  useSocietyChatStore.getState().disconnect();
  vi.unstubAllGlobals();
});

it("hides another session's items until that session is the open one", () => {
  const visualItems = timelineWith("visual-qa-flowchart").items;
  expect(itemsForOpenSession("society:gmail-agent", "society:visual-qa", visualItems)).toEqual([]);
  expect(itemsForOpenSession("society:gmail-agent", "society:gmail-agent", visualItems)).toEqual(visualItems);
  expect(itemsForOpenSession(null, "society:visual-qa", visualItems)).toEqual([]);
});

it("refreshes the agent's routines when a chat save succeeds", async () => {
  const notify = vi.spyOn(cardData, "notifyRoutineChanged");
  const timeline = reduceEvents(EMPTY_TIMELINE, [
    ev("turn_started", { turn_id: "routine-turn", provider: "ollama", model: "local", runner: "brain" }),
    ev("tool_call", { turn_id: "routine-turn", call_id: "save-routine", name: "society_propose_change", input: { kind: "routine", mode: "apply" } }),
    ev("tool_result", { turn_id: "routine-turn", call_id: "save-routine", output: "routine scheduled", is_error: false }),
  ]);
  useSocietyChatStore.setState({ activeSessionId: visual.chatSessionId, timeline });
  render(<AgentChatPanel agent={visual} roster={[visual]} />);
  await waitFor(() => expect(notify).toHaveBeenCalledWith(visual.agentId));
  notify.mockRestore();
});

it("does not paint the previous specialist's transcript after a click onto another agent", () => {
  useSocietyChatStore.setState({
    activeSessionId: visual.chatSessionId,
    timeline: timelineWith("UNIQUE_VISUAL_QA_FLOWCHART"),
  });
  render(<AgentChatPanel agent={gmail} roster={[visual, gmail]} />);
  expect(screen.queryByText("UNIQUE_VISUAL_QA_FLOWCHART")).toBeNull();
  expect(screen.getByTestId("society-chat").getAttribute("data-session-id")).toBe(gmail.chatSessionId);
  expect(screen.getByTestId("society-chat").getAttribute("data-session-ready")).toBe("true");
});

it("shows the previous specialist's own chat again the moment you switch back", () => {
  useSocietyChatStore.setState({
    activeSessionId: visual.chatSessionId,
    timeline: timelineWith("UNIQUE_VISUAL_QA_FLOWCHART"),
  });
  const view = render(<AgentChatPanel agent={gmail} roster={[visual, gmail]} />);
  act(() => {
    useSocietyChatStore.setState({ timeline: timelineWith("UNIQUE_GMAIL_INBOX") });
  });
  view.rerender(<AgentChatPanel agent={visual} roster={[visual, gmail]} />);
  expect(screen.queryByText("UNIQUE_GMAIL_INBOX")).toBeNull();
  expect(screen.getByText("UNIQUE_VISUAL_QA_FLOWCHART")).toBeTruthy();
  expect(screen.getByTestId("society-chat").getAttribute("data-session-id")).toBe(visual.chatSessionId);
});

it("keeps Jarvis on a fresh chat when history refreshes or the card is reopened", () => {
  const jarvis = agent({ agentId: "jarvis", name: "Jarvis", tier: "lead" });
  const session: AgentChatSession = {
    session_id: "previous-chat", title: "Previous chat", provider: "openai", model: "m",
    effort: "low", cwd: "", permission_mode: "ask", surface: "jarvis", vendor_session: null,
    created_ms: 1, updated_ms: 2, message_count: 1, preview: "Previous chat",
  };
  useAgentChatStore.getState().disconnect();
  useAgentChatStore.setState({ activeSessionId: session.session_id, activeSession: session, sessions: [session], timeline: EMPTY_TIMELINE, busy: false });
  useEventStore.setState({ activeKind: "text", activeThreadId: null });
  setJarvisCardMode("chat");
  const view = render(<AgentChatPanel agent={jarvis} roster={[jarvis]} />);
  fireEvent.click(screen.getByRole("button", { name: "society.chat.new_chat" }));
  expect(useAgentChatStore.getState().activeSessionId).toBeNull();
  act(() => useAgentChatStore.setState({ sessions: [{ ...session }] }));
  expect(useAgentChatStore.getState().activeSessionId).toBeNull();
  view.unmount();
  render(<AgentChatPanel agent={jarvis} roster={[jarvis]} />);
  expect(useAgentChatStore.getState().activeSessionId).toBeNull();
});

it("reads archived calls on the actual voice stage and returns to the conversation after hangup while closed", async () => {
  const jarvis = agent({ agentId: "jarvis", name: "Jarvis", tier: "lead" });
  const voice = { kind: "voice", id: "voice-archive", title: "Archived call", preview: "", created_ms: 1, updated_ms: 2, message_count: 2 };
  vi.mocked(fetch).mockImplementation(async (url) => {
    const path = String(url);
    if (path.includes("/api/chats?")) return new Response(JSON.stringify([voice]));
    if (path.includes("/voice/voice-archive/resume")) return new Response(JSON.stringify({ ...voice, messages: [
      { role: "user", text: "Archived question", ts_ms: 1 },
      { role: "assistant", text: "Archived answer", ts_ms: 2 },
    ] }));
    return new Response(JSON.stringify({ providers: [], sessions: [], mapping: [], events: [] }));
  });
  const view = render(<><AgentChatPanel agent={jarvis} roster={[jarvis]} /><DodaiosHistoryRail /></>);
  fireEvent.click(await screen.findByTestId("jarvis-history-voice-row"));
  expect(await screen.findByText("Archived question")).toBeTruthy();
  expect(screen.getByText("Archived answer")).toBeTruthy();
  expect(screen.getByTestId("society-chat").getAttribute("data-mode")).toBe("voice");
  expect(screen.getByTestId("voice-composer")).toBeTruthy();
  expect(screen.queryByTestId("voice-thread-stage")).toBeNull();
  // No Voice | Chat switch any more: the voice composer's keyboard button
  // goes back to the conversation, the history rail reopens the call.
  expect(screen.queryByTestId("society-jarvis-mode-chat")).toBeNull();
  fireEvent.click(screen.getByTestId("voice-mode-exit"));
  expect(screen.getByTestId("society-chat").getAttribute("data-mode")).toBe("chat");
  act(() => setJarvisCardMode("voice"));
  expect(screen.getByText("Archived question")).toBeTruthy();
  view.unmount();
  act(() => {
    setJarvisCardMode("chat");
    useHomeStore.getState().ingest("VoiceSessionEnded", { hangup_reason: "hotkey" }, 3);
  });
  render(<AgentChatPanel agent={jarvis} roster={[jarvis]} />);
  expect(screen.getByTestId("society-chat").getAttribute("data-mode")).toBe("chat");
  expect(screen.queryByText("Archived question")).toBeNull();
  await waitFor(() => expect(fetch).toHaveBeenCalledWith("/api/agent-chat/voice-chat", expect.objectContaining({
    method: "PUT", body: JSON.stringify({ session_id: null, voice_session_id: null }),
  })));
  expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url) === "/api/chats/voice/new")).toBe(false);
});

it.each(["specialist", "lead"] as const)("/clear empties only the %s view and keeps its session and context", (tier) => {
  const current = tier === "lead" ? agent({ agentId: "jarvis", name: "Jarvis", tier }) : gmail;
  const store = tier === "lead" ? useAgentChatStore : useSocietyChatStore;
  const original = timelineWith("PREVIOUS_CONTEXT_TO_KEEP");
  store.getState().openSession(current.chatSessionId!);
  store.setState({ activeSessionId: current.chatSessionId, timeline: original, busy: false });
  setJarvisCardMode("chat");
  const view = render(<AgentChatPanel agent={current} roster={[current]} />);
  expect(screen.getByText("PREVIOUS_CONTEXT_TO_KEEP")).toBeTruthy();
  const input = screen.getByRole("textbox");
  input.textContent = " /clear ";
  fireEvent.input(input);
  fireEvent.keyDown(input, { key: "Enter", code: "Enter" });
  expect(screen.queryByText("PREVIOUS_CONTEXT_TO_KEEP")).toBeNull();
  expect(input.textContent).toBe("");
  expect(store.getState().activeSessionId).toBe(current.chatSessionId);
  expect(store.getState().timeline).toBe(original);
  expect(vi.mocked(fetch).mock.calls.some(([url, options]) =>
    String(url).includes("/messages") || options?.method === "DELETE",
  )).toBe(false);
  act(() => store.setState({ timeline: { ...original, items: [...original.items, ...timelineWith("FIRST_VISIBLE_MESSAGE").items] } }));
  expect(screen.getByText("FIRST_VISIBLE_MESSAGE")).toBeTruthy();
  expect(screen.queryByText("PREVIOUS_CONTEXT_TO_KEEP")).toBeNull();
  view.unmount();
  render(<AgentChatPanel agent={current} roster={[current]} />);
  expect(screen.getByText("FIRST_VISIBLE_MESSAGE")).toBeTruthy();
  expect(screen.queryByText("PREVIOUS_CONTEXT_TO_KEEP")).toBeNull();
});

it("draws no background record in the lead's chat; an agent's own chat keeps its failed routine run", () => {
  const records = (): Timeline => reduceEvents(EMPTY_TIMELINE, [
    ev("user_message", { text: "VISIBLE_MESSAGE" }),
    ev("notice", { kind: "watchdog", status: "done", text: "WATCHDOG_FINDING" }),
    ev("notice", { kind: "memory_learned", status: "done", text: "LEARNED_MEMORY" }),
    ev("notice", { kind: "society_result", source: "routine", status: "failed", agent_name: "A", text: "ROUTINE_FAILED" }),
    ev("notice", { kind: "society_result", source: "routine", status: "done", agent_name: "A", text: "ROUTINE_RESULT" }),
  ]);
  const jarvis = agent({ agentId: "jarvis", name: "Jarvis", tier: "lead" });
  useAgentChatStore.getState().openSession(jarvis.chatSessionId!);
  useAgentChatStore.setState({ activeSessionId: jarvis.chatSessionId, timeline: records(), busy: false });
  setJarvisCardMode("chat");
  const lead = render(<AgentChatPanel agent={jarvis} roster={[jarvis]} />);
  expect(screen.getByText("VISIBLE_MESSAGE")).toBeTruthy();
  // A routine's finished result is the agent's own message, its words in view.
  expect(screen.getByTestId("routine-result")).toBeTruthy();
  expect(screen.getByText("ROUTINE_RESULT")).toBeTruthy();
  for (const hidden of ["WATCHDOG_FINDING", "LEARNED_MEMORY", "society.chat.result_blocked"]) expect(screen.queryByText(hidden)).toBeNull();
  lead.unmount();

  useSocietyChatStore.getState().openSession(gmail.chatSessionId!);
  useSocietyChatStore.setState({ activeSessionId: gmail.chatSessionId, timeline: records(), busy: false });
  render(<AgentChatPanel agent={gmail} roster={[gmail]} />);
  expect(screen.getByText("society.chat.result_blocked")).toBeTruthy();
});

it.each(["specialist", "lead"] as const)("keeps follow-up sending available while the %s is reasoning", async (tier) => {
  const current = tier === "lead" ? agent({ agentId: "jarvis", name: "Jarvis", tier }) : gmail;
  const store = tier === "lead" ? useAgentChatStore : useSocietyChatStore;
  store.getState().disconnect();
  store.getState().openSession(current.chatSessionId!);
  store.setState({ activeSessionId: current.chatSessionId, timeline: reasoningTurn(), busy: false });
  setJarvisCardMode("chat");
  render(<AgentChatPanel agent={current} roster={[current]} />);
  // The lead's empty box offers the call button where Send sits.
  const sendSlot = tier === "lead" ? "composer-call" : "composer-send";
  expect(screen.getByTestId(sendSlot)).toBeTruthy();
  if (tier === "lead") {
    // The Dodaios chat has no Stop button: the word "stop" ends the turn.
    expect(screen.queryByRole("button", { name: "society.chat.stop" })).toBeNull();
    const box = screen.getByRole("textbox");
    expect(box.getAttribute("data-placeholder")).toBe("agent_chat.placeholder_working");
    box.textContent = "stop";
    fireEvent.input(box);
    fireEvent.keyDown(box, { key: "Enter" });
  } else {
    fireEvent.click(screen.getByRole("button", { name: "society.chat.stop" }));
  }
  await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([url, options]) =>
    String(url).includes("/cancel") && options?.method === "POST",
  )).toBe(true));
  act(() => store.setState({
    timeline: reduceEvents(store.getState().timeline, [
      ev("turn_finished", { turn_id: "t-live", status: "done", duration_ms: 12 }),
    ]),
  }));
  expect(screen.getByTestId(sendSlot)).toBeTruthy();
  expect(screen.queryByTestId("composer-cancel")).toBeNull();
});

it("gives the lead a call button instead of the Voice | Chat switch", async () => {
  const jarvis = agent({ agentId: "jarvis", name: "Jarvis", tier: "lead" });
  useAgentChatStore.getState().disconnect();
  useAgentChatStore.setState({ activeSessionId: null, activeSession: null, sessions: [], timeline: EMPTY_TIMELINE, busy: false });
  setJarvisCardMode("chat");
  render(<AgentChatPanel agent={jarvis} roster={[jarvis]} />);
  expect(screen.queryByRole("tablist")).toBeNull();
  expect(screen.queryByTestId("composer-send")).toBeNull();
  fireEvent.click(screen.getByTestId("composer-call"));
  // The card shows the call and the call starts (bound to the chat first).
  expect(screen.getByTestId("society-chat").getAttribute("data-mode")).toBe("voice");
  await waitFor(() => expect(toggleCall).toHaveBeenCalledTimes(1));
  expect(vi.mocked(fetch).mock.calls.some(([url, options]) =>
    String(url) === "/api/agent-chat/voice-chat" && options?.method === "PUT",
  )).toBe(true);
});

it("keeps the specialist's composer on Send without a call button", () => {
  setJarvisCardMode("chat");
  useSocietyChatStore.setState({ activeSessionId: gmail.chatSessionId, timeline: EMPTY_TIMELINE });
  render(<AgentChatPanel agent={gmail} roster={[gmail]} />);
  expect(screen.queryByTestId("composer-call")).toBeNull();
  expect(screen.getByTestId("composer-send")).toBeTruthy();
});

it("routine-check opens the clicked execution instead of folding its instruction", () => {
  const text = "Scheduled routine daily. Follow your CURRENT standing instructions and permissions.\nUse your memory and conversation archive for prior results. For information watches, check sources and dates, remember last-seen items, and report only meaningful new findings.\n\nInspect this execution.";
  render(<UserBubble agentId={gmail.agentId} sessionId={gmail.chatSessionId!} item={{ type: "user", id: "u-88", tsMs: 10000, text, attachments: [] }} />);
  expect(useRoutineNavigation.getState().target).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: /routine_check/ }));
  expect(useRoutineNavigation.getState().target).toEqual({
    agentId: gmail.agentId, sessionId: gmail.chatSessionId, title: "Inspect this execution.", timestamp: 10000,
    legacy: { taskId: "daily", messageId: "u-88" },
  });
});

it("shows stop while the send request is in flight, before the turn stream starts", () => {
  useSocietyChatStore.getState().disconnect();
  useSocietyChatStore.getState().openSession(gmail.chatSessionId!);
  useSocietyChatStore.setState({ activeSessionId: gmail.chatSessionId, timeline: EMPTY_TIMELINE, busy: true });
  render(<AgentChatPanel agent={gmail} roster={[gmail]} />);
  expect(screen.getByRole("button", { name: "society.chat.stop" })).toBeTruthy();
  expect(screen.getByTestId("composer-send")).toBeTruthy();
});

const screenshot: ChatAttachment = {
  name: "screen.png", reference: "screen.png", kind: "image", detail: "A screenshot",
  described_by: "vision", note: "",
};

it("sends an attachment without requiring text", async () => {
  attachmentState.current = [screenshot];
  const store = useSocietyChatStore;
  store.getState().openSession(gmail.chatSessionId!);
  vi.mocked(fetch).mockImplementation(async (url) =>
    String(url).endsWith("/messages")
      ? new Response(JSON.stringify({ turn_id: "sent" }), { status: 200 })
      : new Response(JSON.stringify({ providers: [], sessions: [], mapping: [], events: [] }), { status: 200 }),
  );
  render(<AgentChatPanel agent={gmail} roster={[gmail]} />);
  const send = screen.getByTestId("composer-send") as HTMLButtonElement;
  expect(send.disabled).toBe(false);
  fireEvent.click(send);
  await waitFor(() => expect(attachmentState.clear).toHaveBeenCalledTimes(1));
  const request = vi.mocked(fetch).mock.calls.find(([url]) => String(url).endsWith("/messages"));
  expect(JSON.parse(String(request?.[1]?.body))).toMatchObject({ text: "", attachments: [screenshot] });
});

it("retains the exact draft and attachment when the message request fails", async () => {
  attachmentState.current = [screenshot];
  useSocietyChatStore.getState().openSession(gmail.chatSessionId!);
  vi.mocked(fetch).mockImplementation(async (url) =>
    String(url).endsWith("/messages")
      ? new Response("failed", { status: 503 })
      : new Response(JSON.stringify({ providers: [], sessions: [], mapping: [], events: [] }), { status: 200 }),
  );
  render(<AgentChatPanel agent={gmail} roster={[gmail]} />);
  const field = screen.getByTestId("composer-chip-field");
  field.textContent = "  Please inspect this  ";
  fireEvent.input(field);
  fireEvent.click(screen.getByTestId("composer-send"));
  await waitFor(() => expect(useSocietyChatStore.getState().lastError).toBeTruthy());
  await waitFor(() => expect(screen.getByTestId("composer-chip-field").textContent).toBe("  Please inspect this  "));
  expect(attachmentState.restore).toHaveBeenCalledWith({ attachments: [screenshot], previews: {} });
  expect(screen.getByText("screen.png")).toBeTruthy();
});

it("shows connecting and reconnecting states for a specialist session", () => {
  useSocietyChatStore.getState().openSession(gmail.chatSessionId!);
  render(<AgentChatPanel agent={gmail} roster={[gmail]} />);
  expect(screen.getByText("society.chat.connecting")).toBeTruthy();
  act(() => useSocietyChatStore.setState({ socketState: "closed" }));
  expect(screen.getByText("society.chat.reconnecting")).toBeTruthy();
  act(() => useSocietyChatStore.setState({ socketState: "open" }));
  expect(screen.queryByText("society.chat.reconnecting")).toBeNull();
});
