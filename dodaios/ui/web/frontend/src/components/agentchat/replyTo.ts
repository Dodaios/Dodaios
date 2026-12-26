/** Inline reply/quote reference sent alongside a user message. */
export interface ReplyToPayload {
  message_id: string;
  author: "assistant" | "user";
  text: string;
  excerpt: string;
}

/** Compact metadata for a message being replied to, persisted on events and shown in chat bubbles. */
export interface ReplyToMeta {
  messageId: string;
  author: "assistant" | "user";
  excerpt: string;
}

/** Parse a `reply_to` metadata payload from a persisted event or notice. */
export function parseReplyTo(raw: unknown): ReplyToMeta | undefined {
  if (!raw || typeof raw !== "object") return undefined;
  const obj = raw as Record<string, unknown>;
  const excerpt = typeof obj.excerpt === "string" ? obj.excerpt.trim() : "";
  if (!excerpt) return undefined;
  const messageId = typeof obj.message_id === "string"
    ? obj.message_id.trim()
    : typeof obj.messageId === "string"
      ? obj.messageId.trim()
      : "";
  const author = obj.author === "user" ? "user" : "assistant";
  return { messageId, author, excerpt };
}

export function replyMetaFromPayload(replyTo?: ReplyToPayload | null): ReplyToMeta | undefined {
  return replyTo
    ? { messageId: replyTo.message_id, author: replyTo.author, excerpt: replyTo.excerpt }
    : undefined;
}

/** Who wrote a message on the person's behalf (`author` on `user_message`), if anyone. */
export function messageAuthor(raw: unknown): { agentId: string; name: string } | undefined {
  if (!raw || typeof raw !== "object") return undefined;
  const row = raw as Record<string, unknown>;
  const name = typeof row.name === "string" ? row.name : "";
  return name ? { agentId: typeof row.agent_id === "string" ? row.agent_id : "", name } : undefined;
}
