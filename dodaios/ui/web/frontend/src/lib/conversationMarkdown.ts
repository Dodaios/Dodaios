/**
 * A conversation as one Markdown file: its title, then every message the
 * person can read in it, oldest first, each under a heading that names who
 * wrote it and when.
 *
 * What counts as a message is what was written to be read: the person's own
 * messages (also the ones sent into a running turn and a `/btw` question),
 * the agent's words, and a message another agent wrote into the conversation.
 * The agent's work is no message and stays out: its thinking, its tool calls
 * and what they returned, approvals, usage, status lines, errors, and the
 * prompt the backend composed around an attached file.
 */
import {
  ASIDE_ASKED,
  STEER_PREFIX,
  type TimelineItem,
  type UserAttachment,
} from "@/components/agentchat/reduce";

/** Who wrote a message: the person, the conversation's agent, or someone named. */
export type Speaker = { kind: "person" } | { kind: "agent" } | { kind: "named"; name: string };

export interface ConversationMessage {
  speaker: Speaker;
  /** The message as it was written, Markdown and code fences included. */
  text: string;
  /** The files that went in with it, by name. */
  attachments: string[];
  /** When it was written; null when the conversation does not say. */
  tsMs: number | null;
}

/** The words the file needs in the person's language. */
export interface ConversationLabels {
  person: string;
  /** The conversation's agent ("Claude Code"). */
  agent: string;
  /** The line that names a message's files, given their names. */
  attached: (files: string) => string;
}

const PERSON: Speaker = { kind: "person" };
const AGENT: Speaker = { kind: "agent" };

/** A real moment, or null: an event without a time carries 0 or nothing. */
function moment(ms: unknown): number | null {
  return typeof ms === "number" && Number.isFinite(ms) && ms > 0 ? ms : null;
}

/** The body without the blank lines around it; its own indentation and line breaks stay. */
function body(text: string): string {
  return text.replace(/^(?:[ \t]*\r?\n)+/, "").replace(/\s+$/, "");
}

function names(files: readonly UserAttachment[] | undefined): string[] {
  return (files ?? []).map((file) => file.name).filter(Boolean);
}

interface Placed {
  /** Where it sorts: its own time, never before the item it belongs to. */
  at: number;
  base: number;
  sub: number;
  /** The turn an agent's paragraph belongs to; paragraphs nothing came between are one message. */
  turnId: string | null;
  message: ConversationMessage;
}

/**
 * The messages of a timeline, in the order they were written. The order
 * follows the conversation look (`components/agentchat/chronology.ts`): an
 * item never stands before the one above it, and a turn's paragraph written
 * after the person's next message stands below that message.
 */
export function conversationMessages(items: readonly TimelineItem[]): ConversationMessage[] {
  const placed: Placed[] = [];
  let floor = 0;
  items.forEach((item, base) => {
    const anchor = Math.max(moment(item.type === "turn" ? item.startedMs : item.tsMs) ?? 0, floor);
    floor = anchor;
    if (item.type === "user") {
      // Nobody typed these: a chat command's own turn, a result that came in
      // late, the team engine waking its lead.
      if (item.origin || item.teamEvent) return;
      const text = body(item.text);
      const attachments = names(item.attachments);
      if (!text && attachments.length === 0) return;
      const speaker: Speaker = item.author?.name ? { kind: "named", name: item.author.name } : PERSON;
      placed.push({ at: anchor, base, sub: 0, turnId: null, message: { speaker, text, attachments, tsMs: moment(item.tsMs) } });
      return;
    }
    if (item.type === "turn") {
      let last = anchor;
      item.blocks.forEach((block, sub) => {
        if (block.kind !== "text") return;
        const steered = block.id.startsWith(STEER_PREFIX);
        const text = body(block.text);
        const attachments = steered ? names(block.attachments) : [];
        if (!text && attachments.length === 0) return;
        last = Math.max(moment(block.tsMs) ?? anchor, last);
        placed.push({
          at: last, base, sub, turnId: steered ? null : item.id,
          message: { speaker: steered ? PERSON : AGENT, text, attachments, tsMs: moment(block.tsMs) },
        });
      });
      return;
    }
    if (item.type === "internal") {
      const text = body(item.message.text);
      const name = item.message.sender_name.trim();
      if (!text || !name) return;
      placed.push({ at: anchor, base, sub: 0, turnId: null, message: { speaker: { kind: "named", name }, text, attachments: [], tsMs: moment(item.tsMs) } });
      return;
    }
    if (item.type === "notice" && item.kind === ASIDE_ASKED) {
      // A side question and its answer: asked of the agent, answered beside its work.
      const question = body(String(item.data.question ?? item.text));
      if (!question) return;
      placed.push({ at: anchor, base, sub: 0, turnId: null, message: { speaker: PERSON, text: `/btw ${question}`, attachments: [], tsMs: moment(item.tsMs) } });
      const answer = item.resolved === "done" ? body(String(item.data.answer ?? "")) : "";
      // The card keeps no time for the answer, so the file names none.
      if (answer) placed.push({ at: anchor, base, sub: 1, turnId: null, message: { speaker: AGENT, text: answer, attachments: [], tsMs: null } });
    }
  });
  placed.sort((a, b) => a.at - b.at || a.base - b.base || a.sub - b.sub);

  const messages: ConversationMessage[] = [];
  let openTurn: string | null = null;
  for (const entry of placed) {
    const previous = messages[messages.length - 1];
    if (entry.turnId !== null && entry.turnId === openTurn && previous) {
      // The agent's next paragraph of the same answer: one message, timed where it began.
      previous.text = `${previous.text}\n\n${entry.message.text}`;
      continue;
    }
    messages.push({ ...entry.message });
    openTurn = entry.turnId;
  }
  return messages;
}

/**
 * A date, a time and the zone they are in: "2026-12-03 19:17:05 UTC+01:00".
 * The zone is the reader's own at that moment unless `offsetMinutes` (east of
 * UTC) names another.
 */
export function formatTimestamp(ms: number, offsetMinutes: number = -new Date(ms).getTimezoneOffset()): string {
  const shifted = new Date(ms + offsetMinutes * 60_000);
  const pad = (value: number) => String(value).padStart(2, "0");
  const date = `${shifted.getUTCFullYear()}-${pad(shifted.getUTCMonth() + 1)}-${pad(shifted.getUTCDate())}`;
  const time = `${pad(shifted.getUTCHours())}:${pad(shifted.getUTCMinutes())}:${pad(shifted.getUTCSeconds())}`;
  const away = Math.abs(offsetMinutes);
  const zone = offsetMinutes === 0 ? "UTC" : `UTC${offsetMinutes > 0 ? "+" : "-"}${pad(Math.floor(away / 60))}:${pad(away % 60)}`;
  return `${date} ${time} ${zone}`;
}

/**
 * A body whose last code fence was never closed (an answer stopped half way)
 * gets its closing fence: left open, it would take every later heading of the
 * file into the code block.
 */
export function withClosedFence(text: string): string {
  let open: { mark: string; size: number } | null = null;
  for (const line of text.split("\n")) {
    const fence = /^ {0,3}(`{3,}|~{3,})(.*)$/.exec(line);
    if (!fence) continue;
    const mark = fence[1][0];
    const size = fence[1].length;
    if (!open) {
      // A backtick fence's info string holds no backtick: that line is inline code.
      if (mark === "`" && fence[2].includes("`")) continue;
      open = { mark, size };
    } else if (mark === open.mark && size >= open.size && fence[2].trim() === "") {
      open = null;
    }
  }
  return open ? `${text}\n${open.mark.repeat(open.size)}` : text;
}

function speakerName(speaker: Speaker, labels: ConversationLabels): string {
  if (speaker.kind === "person") return labels.person;
  if (speaker.kind === "agent") return labels.agent;
  return speaker.name;
}

/** One line of plain words: a heading holds no line break. */
function oneLine(text: string): string {
  return text.replace(/\s+/g, " ").trim();
}

/**
 * The file's text: `# title`, then per message `## speaker — time` and the
 * message as it was written. A message without a known time gets its
 * speaker alone; no time is made up for it.
 */
export function conversationMarkdown(input: {
  title: string;
  messages: readonly ConversationMessage[];
  labels: ConversationLabels;
  /** Minutes east of UTC at a moment; the reader's own zone when absent. */
  zoneOffset?: (ms: number) => number;
}): string {
  const { title, messages, labels, zoneOffset } = input;
  const parts = [`# ${oneLine(title)}`];
  for (const message of messages) {
    const who = oneLine(speakerName(message.speaker, labels));
    const when = message.tsMs === null ? "" : formatTimestamp(message.tsMs, zoneOffset?.(message.tsMs));
    parts.push(when ? `## ${who} — ${when}` : `## ${who}`);
    if (message.text) parts.push(withClosedFence(message.text));
    if (message.attachments.length > 0) parts.push(labels.attached(message.attachments.join(", ")));
  }
  return `${parts.join("\n\n")}\n`;
}

/** The file's name: the title without what a file name may not hold, and `.md`. */
export function markdownFilename(title: string, fallback = "conversation"): string {
  const clean = title
    .normalize("NFKC")
    .replace(/[\\/:*?"<>|\u0000-\u001f\u007f]+/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 80)
    .replace(/^[. ]+|[. ]+$/g, "");
  return `${clean || fallback}.md`;
}
