/**
 * Reply-to-message metadata carried in the composer draft and serialized into
 * the sent message so every runner receives the referenced output as context,
 * and the sent user bubble renders it as a compact quote header.
 */
export interface ReplyTarget {
  /** Message or block id, when available. */
  id?: string;
  /** Full text of the assistant message being replied to. */
  text: string;
  /** Optional display name of the sender (e.g. assistant or agent name). */
  author?: string;
}

const REPLY_OPEN = "[reply-quote]";
const REPLY_CLOSE = "[/reply-quote]";
const REPLY_PATTERN = /^\[reply-quote\]\n([\s\S]*?)\n\[\/reply-quote\](?:\n+|$)/;
const MAX_SERIALIZED_QUOTE_CHARS = 1200;

/** Compact single-line preview of a quoted message for banners and bubbles. */
export function replyPreviewText(text: string, maxChars = 160): string {
  const collapsed = text
    .replace(/\r\n?/g, "\n")
    .replace(/\s+/g, " ")
    .trim();
  if (collapsed.length <= maxChars) return collapsed;
  return `${collapsed.slice(0, Math.max(1, maxChars - 1)).trimEnd()}…`;
}

/**
 * Wrap a user's reply with the quoted message block so the model sees exactly
 * which prior output the user is answering.
 */
export function composeReplyMessage(replyTo: ReplyTarget, body: string): string {
  const cleaned = replyTo.text
    .replace(/\r\n?/g, "\n")
    .replaceAll(REPLY_CLOSE, "[/reply-quote ]")
    .trim();
  if (!cleaned) return body;
  const excerpt =
    cleaned.length > MAX_SERIALIZED_QUOTE_CHARS
      ? `${cleaned.slice(0, MAX_SERIALIZED_QUOTE_CHARS - 1).trimEnd()}…`
      : cleaned;
  const trimmedBody = body.trim();
  const block = `${REPLY_OPEN}\n${excerpt}\n${REPLY_CLOSE}`;
  return trimmedBody ? `${block}\n\n${trimmedBody}` : block;
}

/** Extract a leading `[reply-quote]` block from a user message, if present. */
export function splitReplyQuote(message: string): { quote: string; text: string } | null {
  const normalized = message.replace(/\r\n?/g, "\n").trimStart();
  const match = REPLY_PATTERN.exec(normalized);
  if (!match) return null;
  const quote = match[1].trim();
  if (!quote) return null;
  return {
    quote,
    text: normalized.slice(match[0].length),
  };
}
