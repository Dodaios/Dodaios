import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AssistantRow, openAssistantConversation } from "@/components/layout/AssistantRow";
import { resetAssistantActivityForTests } from "@/components/layout/assistantActivity";
import { EMPTY_TIMELINE } from "@/components/agentchat/reduce";
import type { AgentChatSession } from "@/lib/agentChatApi";
import { useAgentChatStore } from "@/store/agentChat";
import { useEventStore } from "@/store/events";
import { useHomeStore } from "@/store/home";

vi.mock("@/hooks/useVoiceMode", () => ({
  useVoiceMode: () => ({ activeProvider: null, activeProviderLabel: null, activeModel: null, sessionActive: false, activeSessionProvider: "", activeSessionModel: "" }),
}));

const newChat = vi.fn();
const original = useAgentChatStore.getState().newChat;

/** The conversation as the chat store holds it: its session, how far its events go, whether a turn runs. */
function conversation(seq: number, more: { running?: boolean; opening?: boolean; sessionId?: string | null } = {}) {
  const sessionId = more.sessionId === undefined ? "lead" : more.sessionId;
  useAgentChatStore.setState({
    activeSessionId: sessionId,
    activeSession: sessionId ? ({ session_id: sessionId, running: more.running ?? false } as AgentChatSession) : null,
    timeline: { ...EMPTY_TIMELINE, lastSeq: seq },
    opening: more.opening ?? false,
  });
}

const activity = () => screen.queryByTestId("assistant-activity")?.getAttribute("data-activity") ?? null;

beforeEach(() => {
  localStorage.clear();
  resetAssistantActivityForTests();
  newChat.mockReset();
  useAgentChatStore.setState({ newChat });
  useEventStore.setState({ activeSection: "chats", assistantName: "George", connected: true, voiceReady: true, voiceState: "idle", activeKind: "text", activeThreadId: null });
  useHomeStore.setState({ agentChatId: null, continuedVoiceId: null, surface: "chat" });
  conversation(10);
});

afterEach(() => {
  cleanup();
  useAgentChatStore.setState({ newChat: original });
});

describe("the assistant's row", () => {
  it("is calm while nothing runs and nothing is new", () => {
    render(<AssistantRow />);
    expect(activity()).toBeNull();
    expect(screen.getByTestId("sidebar-assistant-name").textContent).toBe("Dodaios");
  });

  it("shows a running turn, on the conversation's page and away from it", () => {
    conversation(10, { running: true });
    render(<AssistantRow />);
    expect(activity()).toBe("working");
    act(() => useEventStore.setState({ activeSection: "agentic-ide" }));
    expect(activity()).toBe("working");
    act(() => conversation(14, { running: false }));
    // It finished while a coding thread was on screen: that is news.
    expect(activity()).toBe("unseen");
  });

  it("marks what arrived while another page was on screen, until the conversation is looked at", () => {
    render(<AssistantRow />);
    act(() => useEventStore.setState({ activeSection: "agentic-ide" }));
    expect(activity()).toBeNull();
    act(() => conversation(11));
    expect(activity()).toBe("unseen");
    expect(screen.getByTestId("assistant-activity").getAttribute("aria-label")).toBe("New in the conversation");
    // Written out in the row, as on a thread's row.
    expect(screen.getByTestId("assistant-activity").textContent).toBe("New");
    act(() => useEventStore.setState({ activeSection: "chats" }));
    expect(activity()).toBeNull();
    // Read now: leaving again does not bring the mark back.
    act(() => useEventStore.setState({ activeSection: "visualization" }));
    expect(activity()).toBeNull();
  });

  it("reads nothing as news while the conversation is on screen", () => {
    render(<AssistantRow />);
    act(() => conversation(30));
    expect(activity()).toBeNull();
  });

  it("takes a conversation's first full read as read, not as news (a window that starts on a coding thread)", () => {
    useEventStore.setState({ activeSection: "agentic-ide" });
    conversation(0, { opening: true });
    render(<AssistantRow />);
    expect(activity()).toBeNull();
    // The whole past arrives in one frame.
    act(() => conversation(500, { opening: false }));
    expect(activity()).toBeNull();
    act(() => conversation(501));
    expect(activity()).toBe("unseen");
  });

  it("does not count an agent's own chat on the front page as the conversation being on screen", () => {
    render(<AssistantRow />);
    act(() => useHomeStore.setState({ agentChatId: "agent-1" }));
    expect(screen.getByTestId("sidebar-assistant").getAttribute("aria-current")).toBeNull();
    act(() => conversation(12));
    expect(activity()).toBe("unseen");
  });

  it("opens the one conversation when nothing has opened it yet, and leaves an open one alone", () => {
    conversation(0, { sessionId: null });
    useEventStore.setState({ activeSection: "agentic-ide" });
    render(<AssistantRow />);
    expect(newChat).toHaveBeenCalledTimes(1);
    cleanup();
    newChat.mockReset();
    conversation(10);
    render(<AssistantRow />);
    expect(newChat).not.toHaveBeenCalled();
  });
});

describe("opening the assistant's conversation", () => {
  it("comes back from another page without touching the conversation: what was typed and a running call stay", () => {
    useEventStore.setState({ activeSection: "agentic-ide" });
    render(<AssistantRow />);
    fireEvent.click(screen.getByTestId("sidebar-assistant"));
    expect(useEventStore.getState().activeSection).toBe("chats");
    // Not opened anew: the store keeps its session, its socket and the composer's text.
    expect(newChat).not.toHaveBeenCalled();
    expect(useAgentChatStore.getState().activeSessionId).toBe("lead");
  });

  it("opens nothing again when the conversation is already on screen", () => {
    localStorage.setItem("jarvis.agentChat.leadSession.v1", "lead");
    render(<AssistantRow />);
    fireEvent.click(screen.getByTestId("sidebar-assistant"));
    expect(newChat).not.toHaveBeenCalled();
    expect(useEventStore.getState().activeSection).toBe("chats");
    expect(useAgentChatStore.getState().activeSessionId).toBe("lead");
  });

  it("puts the one conversation back when an earlier chat holds the front page", () => {
    localStorage.setItem("jarvis.agentChat.leadSession.v1", "lead");
    conversation(3, { sessionId: "an-earlier-chat" });
    useEventStore.setState({ activeSection: "agentic-ide" });
    openAssistantConversation();
    expect(newChat).toHaveBeenCalledTimes(1);
    expect(useEventStore.getState().activeSection).toBe("chats");
  });

  it("puts the one conversation back when an agent's own chat holds the front page", () => {
    useEventStore.setState({ activeSection: "visualization" });
    useHomeStore.setState({ agentChatId: "agent-1" });
    openAssistantConversation();
    expect(useHomeStore.getState().agentChatId).toBeNull();
    expect(useEventStore.getState().activeSection).toBe("chats");
    expect(newChat).toHaveBeenCalledTimes(1);
  });

  it("leaves a voice-only front page for the conversation", () => {
    useEventStore.setState({ activeSection: "agentic-ide" });
    useHomeStore.setState({ surface: "voice" });
    openAssistantConversation();
    expect(useHomeStore.getState().surface).toBe("chat");
    expect(useEventStore.getState().activeSection).toBe("chats");
  });
});
