import { seniorNotices } from "@/components/agentchat/chatNotice";
import { AGENT_RESULT_KIND } from "@/components/agentchat/agentResults";
import { PAGE_NOTICE_KIND } from "@/components/agentchat/PageCard";
import {
  ASIDE_ASKED,
  SIDE_THREAD_STARTED,
  type NoticeItem,
  type TimelineItem,
} from "@/components/agentchat/reduce";
import { isRoutineResult } from "@/components/agentchat/routineResult";

/**
 * Notice kinds that Dodaios Chat handles explicitly as conversational rows,
 * interactive cards, or compact single-line activity items.
 */
const PRESERVED_NOTICE_KINDS: ReadonlySet<string> = new Set([
  ...seniorNotices,
  "approval_request",
  "call_recap",
  "call_message",
  PAGE_NOTICE_KIND,
  SIDE_THREAD_STARTED,
  ASIDE_ASKED,
  "message_queued",
  "message_dequeued",
  "context_reset",
  "background_result_lost",
  AGENT_RESULT_KIND,
  "reminder_due",
  "proactive_insight",
  "network_waiting",
  "network_resumed",
]);

/**
 * Internal/background/delegation notice kinds that must never render as raw
 * text walls in Dodaios Chat. The lead assistant's own reply bubble already
 * summarizes delegated outcomes with clickable thread chips.
 */
const SUPPRESSED_NOTICE_KINDS: ReadonlySet<string> = new Set([
  "coding_thread",
  "seat_switched",
  "delegation_report",
  "delegation_result",
  "team_report",
  "agent_report",
  "society_message",
  "memory_learned",
  "memory_updated",
  "watchdog",
  "routine_run",
  "learned_skill",
  "chat_control",
  "proposal_resolved",
  "aside_answered",
  "aside_dismissed",
  "side_thread_finished",
]);

function hasNonEmptyString(value: unknown): boolean {
  return typeof value === "string" && value.trim().length > 0;
}

/**
 * Whether a timeline item is an internal delegation result/report or background
 * maintenance notice that Dodaios Chat must suppress completely.
 */
export function isSuppressedDodaiosNotice(item: TimelineItem): boolean {
  if (item.type !== "notice") return false;
  if (PRESERVED_NOTICE_KINDS.has(item.kind)) return false;
  if (item.kind === "society_result") return !isRoutineResult(item);
  if (SUPPRESSED_NOTICE_KINDS.has(item.kind)) return true;

  // Catch any current or future raw delegated-agent completion payload so it
  // can never spill an internal agent log into the chat transcript.
  if (
    item.kind.startsWith("delegation_") ||
    item.kind.endsWith("_report") ||
    item.kind.endsWith("_delegation_result")
  ) {
    return true;
  }
  if (hasNonEmptyString(item.data.report)) return true;
  if (hasNonEmptyString(item.data.assignment_id)) return true;
  if (item.data.evidence === "agent_report") return true;
  return false;
}

/** Filter suppressed internal/delegation notices while preserving array identity when none match. */
export function withoutSuppressedDodaiosNotices(items: TimelineItem[]): TimelineItem[] {
  return items.some(isSuppressedDodaiosNotice)
    ? items.filter((item) => !isSuppressedDodaiosNotice(item))
    : items;
}

const DEFAULT_MAX_NOTICE_CHARS = 160;

/**
 * Normalize any fallback non-assistant notice into a single clean, bounded line
 * with raw Markdown syntax and file URLs stripped.
 */
export function formatCompactNoticeText(
  item: NoticeItem,
  maxChars = DEFAULT_MAX_NOTICE_CHARS,
): string {
  const preferred =
    typeof item.data.voice === "string" && item.data.voice.trim()
      ? item.data.voice
      : item.text;
  if (!preferred || !preferred.trim()) return "";

  const cleaned = preferred
    .replace(/\[([^\[\]]+)\]\((?:[^()\s]|\([^()]*\))*\)/g, "$1")
    .replace(/\bfile:\/\/\/[^\s)\]]+/gi, "")
    .replace(/```[\s\S]*?```/g, (match) => match.replace(/```[^\n]*\n?|```/g, " "))
    .replace(/`+/g, "")
    .replace(/(^|\s)#{1,6}\s+/g, "$1")
    .replace(/\*\*|__/g, "")
    .replace(/^\s*[-*•]\s+/gm, "")
    .replace(/\(\s*\)/g, "")
    .replace(/\s+/g, " ")
    .trim();

  if (cleaned.length <= maxChars) return cleaned;
  const sliced = cleaned.slice(0, Math.max(1, maxChars - 1)).trimEnd();
  const lastSpace = sliced.lastIndexOf(" ");
  const boundary = lastSpace >= Math.floor(maxChars * 0.6) ? sliced.slice(0, lastSpace) : sliced;
  return `${boundary.replace(/[.,;:\-–—]+$/, "")}…`;
}
