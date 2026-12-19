import { useCallback, useEffect, useLayoutEffect, useMemo, useRef } from "react";

import { SIDE_THREAD_STARTED, STEER_PREFIX, type TimelineItem } from "@/components/agentchat/reduce";
import { scrollViewportOf, useStickToBottom } from "@/hooks/useStickToBottom";

/**
 * The newest message the person sent, and where it sits: a message of its own,
 * a side-thread message sent while a turn was running, or one sent into the
 * running turn (a `steer-` block of that turn). A result that comes back by
 * itself later (`background`) is not something they sent.
 */
export function newestSent(items: TimelineItem[]): { id: string; index: number } | null {
  for (let index = items.length - 1; index >= 0; index -= 1) {
    const item = items[index];
    if (item.type === "user" && item.origin !== "background") return { id: item.id, index };
    if (item.type === "notice" && item.kind === SIDE_THREAD_STARTED) return { id: item.id, index };
    if (item.type !== "turn") continue;
    for (let at = item.blocks.length - 1; at >= 0; at -= 1) {
      const block = item.blocks[at];
      if (block.kind === "text" && block.id.startsWith(STEER_PREFIX)) {
        return { id: `${item.id}:${block.id}`, index };
      }
    }
  }
  return null;
}

/**
 * Keeps a scrollable chat timeline anchored at the bottom while streaming,
 * snaps back to the bottom when the user sends a new message, and observes
 * column/viewport resizes so in-place growth follows without dropping the tail.
 */
export function useChatScrollFollow(items: TimelineItem[], activeSessionId: string | null) {
  const rootRef = useRef<HTMLDivElement | null>(null);
  const columnRef = useRef<HTMLDivElement | null>(null);
  const { rootRef: stickRootRef, atEnd, jumpToEnd, snapToEnd, follow } = useStickToBottom();

  const setRoot = useCallback(
    (node: HTMLDivElement | null) => {
      rootRef.current = node;
      stickRootRef(node);
    },
    [stickRootRef],
  );

  const observedColumn = useRef<HTMLDivElement | null>(null);
  const lastItemIdRef = useRef<string | null>(null);
  const sentIdRef = useRef<string | null>(null);
  const sessionRef = useRef<string | null>(activeSessionId);

  const lastItemId = items[items.length - 1]?.id ?? null;
  const sent = useMemo(() => newestSent(items), [items]);
  const hasContent = items.length > 0;

  useLayoutEffect(() => {
    if (sessionRef.current !== activeSessionId) {
      sessionRef.current = activeSessionId;
      lastItemIdRef.current = null;
      sentIdRef.current = null;
    }
    const previousId = lastItemIdRef.current;
    const previousSentId = sentIdRef.current;
    lastItemIdRef.current = lastItemId;
    sentIdRef.current = sent?.id ?? null;
    if (!rootRef.current || !lastItemId) return;
    if (sent && sent.id !== previousSentId && previousId !== null) {
      const previousAt = items.findIndex((item) => item.id === previousId);
      if (previousAt >= 0 && sent.index >= previousAt) {
        snapToEnd();
        return;
      }
    }
    // A streaming turn can update many times between paints. Its observer
    // follows actual growth without forcing layout for every text fragment.
    if (lastItemId === previousId && sentIdRef.current === previousSentId &&
        observedColumn.current && observedColumn.current === columnRef.current) return;
    follow();
  }, [lastItemId, sent, activeSessionId, items, follow, snapToEnd]);

  useEffect(() => {
    const column = columnRef.current;
    const viewport = scrollViewportOf(rootRef.current);
    if (!column || !viewport || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => follow());
    ro.observe(column);
    ro.observe(viewport);
    observedColumn.current = column;
    return () => {
      observedColumn.current = null;
      ro.disconnect();
    };
  }, [hasContent, follow]);

  return { setRoot, columnRef, atEnd, jumpToEnd };
}
