import type { ChatAttachment, SentMessage } from "@/lib/agentChatApi";
import type { NoticeItem, ReplyToMeta, Timeline, TimelineItem, UserItem } from "./reduce";
import { bindSentPreview, pendingPreviewFor } from "./sentPreviews";

/**
 * A message the person sent that the conversation has not recorded yet.
 *
 * The backend writes the person's `user_message` only after it has prepared
 * the turn (the seat, the screen context, the history), and the socket then
 * carries it here. That took about a second, and for that second Enter seemed
 * to do nothing: the box was empty and the chat had not moved (maintainer,
 * 2026-11-16). The outbox draws the message, and the assistant typing under
 * it, the moment it is sent; its own event replaces it when it arrives.
 */
export interface OutboxEntry {
  /** Local id; also the id of the drawn message. */
  id: string;
  /** The chat it went to; null while a new chat's session is still being created. */
  sessionId: string | null;
  item: UserItem;
  /** Only a receipt newer than this published cursor can settle this send. */
  afterSeq: number;
  /** Sent while the agent works: it waits above the composer, not in the conversation. */
  waits?: boolean;
  /** The turn the backend started for it; that turn on screen means the message was recorded. */
  turnId?: string;
}

/** Marks a drawn message the conversation has not recorded yet. */
const LOCAL_ID = "local-send-";

export function isUnrecorded(item: TimelineItem | undefined): boolean {
  return item?.type === "user" && item.id.startsWith(LOCAL_ID);
}

/**
 * How much earlier than the send the backend's stamp on the same message may
 * read, when no event order is known yet. The browser stamps the send
 * before the request leaves; a little room keeps a rounding from hiding the
 * match, and an identical older message from counting as this one.
 */
const CLOCK_ROOM_MS = 2_000;

let counter = 0;

/** The drawn message for a send, built from what the composer held. */
export function outboxEntry(
  sessionId: string | null,
  text: string,
  attachments: readonly ChatAttachment[],
  nowMs: number,
  replyTo?: ReplyToMeta,
  afterSeq = 0,
): OutboxEntry {
  counter += 1;
  const id = `${LOCAL_ID}${nowMs}-${counter}`;
  return {
    id,
    sessionId,
    afterSeq,
    item: {
      type: "user",
      id,
      text,
      attachments: attachments.map((file) => {
        const preview = pendingPreviewFor(file);
        return {
          name: file.name,
          kind: file.kind,
          describedBy: file.described_by,
          ...(preview ? { url: preview } : {}),
        };
      }),
      ...(replyTo ? { replyTo } : {}),
      tsMs: nowMs,
    },
  };
}

/** Recorded after the send. The event order decides; clocks only before any event was read. */
function isNewer(entry: OutboxEntry, item: UserItem | NoticeItem): boolean {
  return entry.afterSeq ? Number(item.id.slice(2)) > entry.afterSeq : item.tsMs >= entry.item.tsMs - CLOCK_ROOM_MS;
}

/**
 * The entries whose own message is in `items` now. Each recorded message
 * answers one entry, oldest first, so two identical messages sent one after
 * the other each wait for their own.
 */
function matches(entries: readonly OutboxEntry[], items: readonly TimelineItem[]): Map<string, UserItem> {
  const done = new Map<string, UserItem>();
  if (!entries.length) return done;
  const taken = new Set<string>();
  for (const entry of entries) {
    const files = entry.item.attachments;
    const match = items.find((item): item is UserItem => item.type === "user" && !item.origin && !item.author && !taken.has(item.id)
      && item.text === entry.item.text && isNewer(entry, item)
      && item.attachments.length === files.length
      && files.every((file, i) => file.name === item.attachments[i].name));
    if (!match) continue;
    taken.add(match.id);
    done.set(entry.id, match);
  }
  return done;
}

/**
 * A sent message whose own `user_message` never came back (the backend wrote
 * it differently, or the socket missed it) stops being drawn after this long;
 * the next read of the conversation shows what was recorded.
 */
const GIVE_UP_MS = 30_000;
/** The same for a queued message: its waiting line is only a socket frame away. */
const QUEUED_GIVE_UP_MS = 1_500;

/**
 * How long the drawn message may still wait for its record once the backend
 * answered. 0: it was steered into the running turn, answered beside it or
 * waits in a queue, and is drawn there, never as a message of its own.
 */
export function outboxPatienceMs(entry: OutboxEntry, sent: SentMessage): number {
  if (sent.queued) return entry.waits ? QUEUED_GIVE_UP_MS : 0;
  return sent.ritual || sent.steered || sent.side_thread || sent.aside ? 0 : GIVE_UP_MS;
}

/** Its waiting line, or the turn started for it, is on screen, so the drawn copy is done. */
function superseded(entry: OutboxEntry, items: readonly TimelineItem[]): boolean {
  return items.some((item) => (item.type === "turn"
    ? item.id === entry.turnId
    : Boolean(entry.waits) && item.type === "notice" && item.kind === "message_queued"
      && (typeof item.data.typed === "string" ? item.data.typed : item.text) === entry.item.text
      && isNewer(entry, item)));
}

/** Commit preview bindings only on receipt delivery, never during a render. */
export function settleOutbox(entries: OutboxEntry[], sessionId: string, timeline: Timeline): OutboxEntry[] {
  const mine = entries.filter((entry) => entry.sessionId === sessionId);
  const done = matches(mine, timeline.items);
  const gone = new Set(mine.filter((entry) => !done.has(entry.id) && superseded(entry, timeline.items)));
  if (!done.size && !gone.size) return entries;
  const waiting: OutboxEntry[] = [];
  for (const entry of entries) {
    if (gone.has(entry)) continue;
    const match = done.get(entry.id);
    if (!match) {
      // A second queued send may have started before the first receipt arrived.
      // Do not let a later render or event reuse that receipt.
      waiting.push(entry.sessionId === sessionId ? { ...entry, afterSeq: Math.max(entry.afterSeq, timeline.lastSeq) } : entry);
      continue;
    }
    for (const [index, attachment] of match.attachments.entries()) {
      const sent = entry.item.attachments[index];
      if (attachment.url && sent.url && attachment.kind === "image") bindSentPreview(attachment.url, sent.url);
    }
  }
  return waiting;
}

/** The entries still waiting for their own message; `entries` itself when none arrived. */
export function pendingEntries(entries: readonly OutboxEntry[], items: readonly TimelineItem[]): readonly OutboxEntry[] {
  const done = matches(entries, items);
  return done.size ? entries.filter((entry) => !done.has(entry.id)) : entries;
}

/** The conversation as drawn: what was recorded, then this chat's messages still on their way. */
export function withOutbox(items: TimelineItem[], entries: readonly OutboxEntry[] | undefined, sessionId: string | null): TimelineItem[] {
  if (!entries?.length) return items;
  const mine = entries.filter((entry) => entry.sessionId === sessionId && !entry.waits);
  if (!mine.length) return items;
  const waiting = pendingEntries(mine, items);
  return waiting.length ? [...items, ...waiting.map((entry) => entry.item)] : items;
}
