// REST client for per-session chat topic branches and global emergency STOP.

export interface ChatTopic {
  topic_id: string;
  session_id: string;
  name: string;
  provider: string;
  model: string;
  created_ms: number;
  updated_ms: number;
  turn_count: number;
}

export interface SessionTopicsPayload {
  session_id: string;
  topics: ChatTopic[];
  turn_topics: Record<string, string>;
}

export interface StopAllResponse {
  stopped: number;
}

async function parseJson<T>(res: Response, fallback: string): Promise<T> {
  if (!res.ok) {
    let detail = fallback;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === "string" && body.detail.trim()) {
        detail = body.detail;
      }
    } catch {
      // Non-JSON error body; keep fallback.
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export async function fetchSessionTopics(sessionId: string): Promise<SessionTopicsPayload> {
  const res = await fetch(`/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/topics`, {
    cache: "no-store",
  });
  return parseJson<SessionTopicsPayload>(res, "topics-fetch-failed");
}

export async function createSessionTopic(
  sessionId: string,
  input: { name: string; provider?: string; model?: string },
): Promise<ChatTopic> {
  const res = await fetch(`/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/topics`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      name: input.name,
      provider: input.provider ?? "",
      model: input.model ?? "",
    }),
  });
  const body = await parseJson<{ topic: ChatTopic }>(res, "topic-create-failed");
  return body.topic;
}

export async function updateSessionTopic(
  sessionId: string,
  topicId: string,
  patch: { name?: string; provider?: string; model?: string },
): Promise<ChatTopic> {
  const res = await fetch(
    `/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/topics/${encodeURIComponent(topicId)}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    },
  );
  const body = await parseJson<{ topic: ChatTopic }>(res, "topic-update-failed");
  return body.topic;
}

export async function deleteSessionTopic(sessionId: string, topicId: string): Promise<void> {
  const res = await fetch(
    `/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/topics/${encodeURIComponent(topicId)}`,
    { method: "DELETE" },
  );
  await parseJson<{ deleted: boolean }>(res, "topic-delete-failed");
}

export async function assignTurnTopic(
  sessionId: string,
  turnId: string,
  topicId: string | null,
): Promise<{ session_id: string; turn_id: string; topic_id: string | null }> {
  const res = await fetch(
    `/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/turns/${encodeURIComponent(turnId)}/topic`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ topic_id: topicId }),
    },
  );
  return parseJson(res, "turn-topic-assign-failed");
}

export async function stopAllAgentChatTurns(via = "topbar"): Promise<StopAllResponse> {
  const res = await fetch("/api/agent-chat/stop-all", {
    method: "POST",
    headers: { "x-jarvis-stop-via": via },
  });
  return parseJson<StopAllResponse>(res, "stop-all-failed");
}
