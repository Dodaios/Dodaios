import type { UserAttachment } from "@/components/agentchat/userAttachment";
import type { ThinkingTraceSnapshot } from "@/lib/thinkingSteps";
import type { MessageRole } from "@/types/messages";

export interface ChatMessage {
  attachments?: UserAttachment[];
  id: string;
  role: MessageRole;
  content: string;
  ts: number;
  thread_id?: string;
  displayText?: string;
  displayLanguage?: string;
  /**
   * The reasoning trace behind a stored assistant reply (replayed from the
   * backend's record when a conversation is opened). Live replies carry
   * theirs in `thinkingTraces` instead; this travels with a loaded message
   * so every surface that seeds itself from the list — the voice lane, the
   * chat column — can show the steps without a second lookup.
   */
  trace?: ThinkingTraceSnapshot;
}
