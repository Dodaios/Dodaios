// Pure timeline filters for chat topic branches and "Final answers only" mode.

import { waitsOnCard, type TimelineItem, type TurnBlock, type TurnItem } from "@/components/agentchat/reduce";

/**
 * Filter timeline items to a single topic branch, keeping each matching turn
 * together with the immediately preceding user message that prompted it.
 */
export function filterItemsByTopic(
  items: TimelineItem[],
  activeTopicId: string | null,
  turnTopics: Record<string, string>,
): TimelineItem[] {
  if (!activeTopicId) return items;
  const keepIndices = new Set<number>();
  for (let i = 0; i < items.length; i += 1) {
    const item = items[i];
    if (item.type !== "turn") continue;
    if (turnTopics[item.id] !== activeTopicId) continue;
    keepIndices.add(i);
    // Keep the user prompt immediately preceding this turn so the answer has context.
    for (let prev = i - 1; prev >= 0; prev -= 1) {
      const candidate = items[prev];
      if (candidate.type === "turn") break;
      if (candidate.type === "user") {
        keepIndices.add(prev);
        break;
      }
    }
  }
  return items.filter((_, index) => keepIndices.has(index));
}

function isBlockingToolBlock(block: TurnBlock): boolean {
  if (block.kind !== "tool") return false;
  return Boolean(block.approval && block.approval.decision === null) || waitsOnCard(block);
}

/**
 * Keep only the final assistant answer block(s) of each turn (plus any open
 * approval/question card that still needs the user's decision), hiding
 * intermediate thinking traces and tool execution steps.
 */
export function stripIntermediateSteps(turn: TurnItem): TurnItem {
  let lastTextIndex = -1;
  for (let i = turn.blocks.length - 1; i >= 0; i -= 1) {
    const block = turn.blocks[i];
    if (block.kind === "text" && block.text.trim()) {
      lastTextIndex = i;
      break;
    }
  }
  if (lastTextIndex < 0) {
    // Turn has not produced a final answer yet (e.g. still streaming or failed):
    // keep open blocking cards if any, or leave running turn untouched so status stays visible.
    if (turn.status === "running") return turn;
    const blocking = turn.blocks.filter(isBlockingToolBlock);
    return blocking.length === turn.blocks.length ? turn : { ...turn, blocks: blocking };
  }
  let firstFinalText = lastTextIndex;
  while (firstFinalText > 0 && turn.blocks[firstFinalText - 1].kind === "text") {
    firstFinalText -= 1;
  }
  const kept: TurnBlock[] = [];
  for (let i = 0; i < turn.blocks.length; i += 1) {
    const block = turn.blocks[i];
    if (i >= firstFinalText && i <= lastTextIndex) {
      kept.push(block);
    } else if (isBlockingToolBlock(block)) {
      kept.push(block);
    }
  }
  if (kept.length === turn.blocks.length) return turn;
  return { ...turn, blocks: kept };
}

export function applyFinalAnswersOnly(items: TimelineItem[], enabled: boolean): TimelineItem[] {
  if (!enabled) return items;
  return items.map((item) => (item.type === "turn" ? stripIntermediateSteps(item) : item));
}
