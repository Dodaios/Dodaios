import { createContext } from "react";
import type { TimelineItem, TurnBlock } from "@/components/agentchat/reduce";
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

/** Project the visible history only. Session replay, the model's context and
 * the cursor for a cleared view all continue to use the original records. */
export function conversationHistory(items: TimelineItem[]): TimelineItem[] {
  const visible: TimelineItem[] = [];
  for (const item of items) {
    if (item.type === "user") {
      if (!item.origin && (item.text.trim() || item.attachments.length)) visible.push(item);
      continue;
    }
    if (item.type === "turn") {
      // Keep a live turn and interactive questions functional. Once settled,
      // only actual words belong in history, including a partial reply.
      if (item.status === "running" || item.blocks.some(needsInput)) {
        visible.push(item);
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
    }
  }
  return visible;
}
