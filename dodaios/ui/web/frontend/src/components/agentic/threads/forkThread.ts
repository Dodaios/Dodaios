import { useIdeThreadsStore } from "@/store/ideThreads";
import { useThreadChatStore } from "./threadModel";

/**
 * Fork a coding thread (optionally at a specific completed turn or into a
 * fresh git worktree), file it under the source's project in the sidebar,
 * refresh the session list, and open the newly forked thread.
 */
export async function forkCodingThread(input: {
  sessionId: string;
  projectId: string;
  title: string;
  worktree?: boolean;
  upToTurnId?: string;
}): Promise<void> {
  const { forkAgentChatSession } = await import("@/lib/threadSessionsApi");
  const copy = await forkAgentChatSession(input.sessionId, {
    worktree: input.worktree,
    title: input.title,
    ...(input.upToTurnId ? { up_to_turn_id: input.upToTurnId } : {}),
  });
  if (input.projectId) {
    useIdeThreadsStore.getState().rememberProject(copy.session_id, input.projectId);
  }
  await useThreadChatStore.getState().loadSessions();
  useIdeThreadsStore.getState().openThread(copy.session_id, input.projectId);
}
