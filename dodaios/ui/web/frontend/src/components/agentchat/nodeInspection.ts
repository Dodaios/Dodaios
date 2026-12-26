import type { TurnBlock } from "./reduce";

/**
 * Older servers emitted one media-only message for each frame a node tool
 * inspected. Match the archived URL to the actual look result in this turn.
 * Other tools can finish between the result and its automatic receipts.
 */
export function isNodeInspectionReceipt(blocks: readonly TurnBlock[], text: string): boolean {
  const url = /^!\[image\]\(<(\/api\/outputs\/chat-media-[^>]+)>\)$/.exec(text)?.[1];
  if (!url) return false;
  return blocks.some(block => {
    if (block.kind !== "tool") return false;
    if (block.subagent && isNodeInspectionReceipt(block.subagent.blocks, text)) return true;
    if (!/(?:^|__|[.:/])(?:node|clip)$/i.test(block.name) || !block.output?.includes(url)) return false;
    const input = block.input as { operation?: unknown; arguments?: { operation?: unknown } } | null;
    return String(input?.arguments?.operation ?? input?.operation).trim().toLowerCase() === "look";
  });
}
