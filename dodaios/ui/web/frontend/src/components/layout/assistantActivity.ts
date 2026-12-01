import { useEffect } from "react";
import { create } from "zustand";

import { useAgentChatStore } from "@/store/agentChat";
import { useEventStore } from "@/store/events";
import { useHomeStore } from "@/store/home";

/** What the assistant's conversation is doing, as its sidebar row shows it. */
export type AssistantActivity = "working" | "unseen" | "idle";

/**
 * How far each conversation was read: the sequence number of the last event
 * the person had on screen. Kept for this run of the window only. After a
 * reload the first full read counts as read, so nothing old shows as new.
 */
const useReadMarks = create<{ read: Record<string, number> }>(() => ({ read: {} }));

/** Tests start from nothing read. */
export function resetAssistantActivityForTests(): void {
  useReadMarks.setState({ read: {} });
}

/** Is the main area showing the assistant's own conversation (not an agent's chat on the same page)? */
export function useAssistantOnStage(): boolean {
  const onChats = useEventStore((state) => state.activeSection === "chats");
  const agentChat = useHomeStore((state) => state.agentChatId !== null);
  return onChats && !agentChat;
}

/**
 * The assistant's conversation as one of three states, from what its chat
 * store holds: a turn that runs, events that arrived while the conversation
 * was not on screen, or nothing to report.
 *
 * The store keeps its connection while another page is on screen, so its
 * sequence number goes on counting there. The conversation is opened here
 * too when nothing has opened it yet: a window that starts on a coding
 * thread still knows what the assistant is doing.
 */
export function useAssistantActivity(): AssistantActivity {
  const onStage = useAssistantOnStage();
  const sessionId = useAgentChatStore((state) => state.activeSessionId);
  const seq = useAgentChatStore((state) => state.timeline.lastSeq);
  // The first frame of a conversation is its whole past, not news.
  const settled = useAgentChatStore((state) => !state.opening);
  const running = useAgentChatStore((state) => state.activeSession?.running === true);
  const read = useReadMarks((state) => (sessionId ? state.read[sessionId] : undefined));
  const agentChat = useHomeStore((state) => state.agentChatId !== null);
  const voiceHeld = useHomeStore((state) => Boolean(state.continuedVoiceId));
  const voiceThread = useEventStore((state) => state.activeKind === "voice" && Boolean(state.activeThreadId));

  // Nothing opened the one conversation yet (the window started elsewhere):
  // open it, under the same conditions the front page opens it itself.
  useEffect(() => {
    if (sessionId !== null || agentChat || voiceHeld || voiceThread) return;
    useAgentChatStore.getState().newChat();
  }, [sessionId, agentChat, voiceHeld, voiceThread]);

  useEffect(() => {
    if (!sessionId || !settled || seq <= 0) return;
    if (!onStage && read !== undefined) return;
    if (read === seq) return;
    useReadMarks.setState((state) => ({ read: { ...state.read, [sessionId]: seq } }));
  }, [sessionId, settled, seq, onStage, read]);

  if (running) return "working";
  if (!onStage && sessionId && read !== undefined && seq > read) return "unseen";
  return "idle";
}
