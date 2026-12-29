/** Let a thread a usage limit stopped go on at the reset, or call that off; the thread's events tell the outcome. */
export async function changeLimitResume(sessionId: string, turnId: string, operation: "schedule" | "cancel"): Promise<void> {
  const response = await fetch(`/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/limit-resume`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ operation, turn_id: turnId }),
  });
  if (!response.ok) throw new Error(`limit-resume-failed: ${response.status}`);
}
