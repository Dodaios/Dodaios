/** REST client for standalone inline outbound draft cards (`POST .../drafts/{id}`). */

export type DraftAction = "send" | "save_draft" | "discard";

export interface DraftResolveResponse {
  ok: boolean;
  draft_id: string;
  decision: DraftAction;
  url?: string;
}

export async function resolveAgentChatDraft(
  sessionId: string,
  draftId: string,
  action: DraftAction,
  edits?: Record<string, string>,
): Promise<DraftResolveResponse> {
  const res = await fetch(
    `/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/drafts/${encodeURIComponent(draftId)}`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        action,
        ...(action !== "discard" && edits && Object.keys(edits).length ? { edits } : {}),
      }),
    },
  );
  const body = (await res.json().catch(() => ({}))) as Record<string, unknown>;
  if (!res.ok) {
    const detail = typeof body.detail === "string" ? body.detail : "draft-failed";
    throw new Error(detail);
  }
  return body as unknown as DraftResolveResponse;
}
