import type { HandoverSessionInput } from "@/lib/threadSessionsApi";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useThreadChatStore, type ThreadChatStore } from "./threadModel";

/**
 * Execute a context handover (`POST /api/agent-chat/sessions/{id}/handover`)
 * and reconcile the sidebar session list plus either the newly opened thread
 * or the active column's session & draft state.
 */
export async function executeThreadHandover({
  chat,
  sessionId,
  projectId,
  input,
}: {
  chat: ThreadChatStore;
  sessionId: string;
  projectId: string;
  input: HandoverSessionInput;
}): Promise<void> {
  const { handoverAgentChatSession } = await import("@/lib/threadSessionsApi");
  const result = await handoverAgentChatSession(sessionId, input);
  await useThreadChatStore.getState().loadSessions();
  if (input.mode === "new_thread" && result.session_id !== sessionId) {
    useIdeThreadsStore.getState().openThread(result.session_id, projectId);
    return;
  }
  // Keep the active column in sync even if the WebSocket frame lags slightly.
  chat.setState((state) => (
    state.activeSessionId === result.session_id
      ? {
          activeSession: { ...state.activeSession, ...result },
          draft: {
            ...state.draft,
            provider: result.provider,
            model: result.model,
            effort: result.effort,
            speed: result.speed ?? "",
            permissionMode: result.permission_mode,
            buildMode: result.build_mode ?? "",
          },
        }
      : state
  ));
}
