import { useMemo } from "react";
import { EMPTY_TIMELINE, reduceEvents } from "@/components/agentchat/reduce";
import { useThreadChat } from "./threadModel";

/** Display only. Never seed the socket cursor with a fragment of a conversation. */
export function useQuestionPreview() {
  const chat = useThreadChat();
  const events = chat((state) => {
    const row = state.sessions.find((s) => s.session_id === state.activeSessionId);
    const preview = row?.question_preview;
    if (!preview?.length || preview[0].seq < Math.max(row?.cleared_seq ?? 0, state.activeSession?.cleared_seq ?? 0)) return;
    if (preview[preview.length - 1].seq > state.timeline.lastSeq) return preview;
  });
  return useMemo(() => events && reduceEvents(EMPTY_TIMELINE, events), [events]);
}
