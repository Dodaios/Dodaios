import { json } from "./agentChatApi";

/** Acceptance only. The runner reports the final outcome in the activity stream. */
export async function stopActivity(sessionId: string, turnId: string, taskId: string): Promise<boolean> {
  const result = await json<{ accepted: boolean }>(
    await fetch(`/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/activities/stop`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ turn_id: turnId, task_id: taskId }),
    }),
    "stop-activity-failed",
  );
  return result.accepted === true;
}
