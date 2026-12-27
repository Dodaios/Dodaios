import type { Timeline, TimelineItem } from "./reduce";

/** The bullet lines a `memories_used` event carried. Anything else is dropped. */
function memoryLines(raw: unknown): string[] {
  if (!Array.isArray(raw)) return [];
  return raw.filter((line): line is string => typeof line === "string");
}

function sameLines(left: readonly string[], right: readonly string[]): boolean {
  return left.length === right.length && left.every((line, index) => line === right[index]);
}

/**
 * The person's message this turn answered, with the lines that were in its prompt.
 *
 * The turn names the message: the one just before it. Until that turn is in
 * the timeline, it is the latest message the person wrote. The same lines
 * again leave the timeline unchanged.
 */
function place(items: TimelineItem[], turnId: string, lines: string[]): TimelineItem[] | null {
  let index = -1;
  if (turnId) {
    const turnAt = items.findIndex((item) => item.type === "turn" && item.id === turnId);
    if (turnAt > 0) {
      for (let at = turnAt - 1; at >= 0; at -= 1) {
        if (items[at].type === "user") {
          index = at;
          break;
        }
      }
    }
  }
  if (index < 0) {
    for (let at = items.length - 1; at >= 0; at -= 1) {
      const item = items[at];
      if (item.type === "user" && !item.origin) {
        index = at;
        break;
      }
    }
  }
  const item = index >= 0 ? items[index] : undefined;
  if (!item || item.type !== "user") return null;
  if (item.memories && sameLines(item.memories, lines)) return null;
  const next = items.slice();
  next[index] = { ...item, memories: lines };
  return next;
}

/** Fold one `memories_used` event onto the message it belongs to. */
export function withAttachedMemories(tl: Timeline, turnId: string, raw: unknown): Timeline {
  const items = place(tl.items, turnId, memoryLines(raw));
  return items ? { ...tl, items } : tl;
}
