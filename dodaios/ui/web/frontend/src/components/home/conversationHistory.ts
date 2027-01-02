import { seniorNotices } from "@/components/agentchat/chatNotice";
import { createContext } from "react";
import type { TimelineItem, TurnBlock, TurnItem, UserItem } from "@/components/agentchat/reduce";
import { isNodeSlug } from "@/components/nodes/nodeModel";
import { splitNodeRef } from "@/store/nodePeek";

/** Set only around the assistant's own conversation, including its bar view. */
export const AssistantHistory = createContext(false);

function needsInput(block: TurnBlock): boolean {
  return block.kind === "tool" && Boolean(
    block.approval?.decision === null ||
    (block.question && !block.question.closed) ||
    block.credential?.status === null,
  );
}

/** The answer to the person's latest message when it failed, with that message. */
export function failedAnswer(items: readonly TimelineItem[]): { turn: TurnItem; message: UserItem } | null {
  let message: UserItem | null = null;
  let turn: TurnItem | null = null;
  // Work the person did not ask for (a report, a routine) neither counts as
  // the answer nor hides that it failed.
  let own = false;
  for (const item of items) {
    if (item.type === "user") {
      own = !item.origin;
      if (own) [message, turn] = [item, null];
    } else if (item.type === "turn" && own) {
      turn = item;
    }
  }
  if (!message || !turn) return null;
  const silent = !turn.blocks.some((block) => block.kind === "text" && block.text.trim());
  const failed = turn.status === "error" || (turn.status === "done" && silent && Boolean(turn.error));
  return failed ? { turn, message } : null;
}

/** Project the visible history only. Session replay, the model's context and
 * the cursor for a cleared view all continue to use the original records. */
export function conversationHistory(items: TimelineItem[]): TimelineItem[] {
  const visible: TimelineItem[] = [];
  const failed = failedAnswer(items)?.turn;
  // The line of an answer that waits for the network right now. Without it the
  // person sees only the pet at work, for as long as they are offline.
  const offline = new Set(items.flatMap((item) => {
    const last = item.type === "turn" && item.status === "running" ? item.networkNotices?.at(-1) : undefined;
    return last?.kind === "network_waiting" && !last.pausedEarlier ? [last] : [];
  }));
  for (const item of items) {
    if (item.type === "user") {
      if (!item.origin && (item.text.trim() || item.attachments.length)) visible.push(item);
      continue;
    }
    if (item.type === "turn") {
      // Keep a live turn and interactive questions functional. Once settled,
      // only actual words belong in history, including a partial reply.
      // An unanswered message says why; older failures stay out of the way.
      if (item.status === "running" || item.blocks.some(needsInput)) {
        visible.push(item);
      } else if (item === failed) {
        visible.push(item.error === null ? { ...item, error: "" } : item);
      } else {
        const blocks = item.blocks.filter((block) => block.kind === "text" && block.text.trim());
        if (blocks.length) {
          visible.push(blocks.length === item.blocks.length && !item.error
            ? item
            : { ...item, blocks, error: null, errorDetails: null });
        }
      }
      continue;
    }
    if (item.type !== "notice") continue;
    if (seniorNotices.has(item.kind)) {
      visible.push(item);
      continue;
    }
    // Some real messages arrive through the notice stream. Default to
    // excluding new system events instead of rendering their raw text.
    switch (item.kind) {
      case "report": {
        // The node card owns the live editor's automatic open. Keep it
        // throughout the build and on replay, without exposing log reports.
        const ref = item.data.artifact;
        if (item.text.trim() && typeof ref === "string" && isNodeSlug(splitNodeRef(ref)?.slug)) {
          visible.push(item);
        }
        break;
      }
      case "call_recap":
        if (item.status !== "empty" || Number(item.data.duration_s) !== 0) visible.push(item);
        break;
      case "call_message":
      case "message_queued":
      case "message_dequeued":
        visible.push(item);
        break;
      case "side_thread_started":
      case "aside_asked":
        // Preserve the question and any answers, without a historical
        // provider diagnostic or stop marker beside them.
        visible.push(["failed", "interrupted", "stopped"].includes(item.resolved)
          ? { ...item, resolved: "closed" }
          : item);
        break;
      case "approval_request":
        if (!item.resolved) visible.push(item);
        break;
      case "network_waiting":
        if (offline.has(item)) visible.push(item);
        break;
    }
  }
  return visible;
}
