import { useEffect, useRef, useState } from "react";
import { STEER_PREFIX, type TextBlock, type TimelineItem } from "@/components/agentchat/reduce";
import { flattenMarks } from "@/lib/plainMarks";
import { useThreadChat } from "../threadModel";

/** An answer is written down up to this long before the agent begins to say it. */
const AHEAD_MS = 5000;

function newestAnswer(items: readonly TimelineItem[]): TextBlock | null {
  const turn = items[items.length - 1];
  if (turn?.type !== "turn") return null;
  for (let i = turn.blocks.length - 1; i >= 0; i -= 1) {
    const block = turn.blocks[i];
    if (block.kind === "text" && !block.id.startsWith(STEER_PREFIX)) return block;
  }
  return null;
}

/**
 * What the agent says right now: the answer that arrived with this stretch of
 * speech. "" while it is quiet, and for an answer that was said before.
 */
export function useSpoken(sessionId: string, speaking: boolean): string {
  const chat = useThreadChat();
  const answer = chat((state) => (state.activeSessionId === sessionId ? newestAnswer(state.timeline.items) : null));
  const newest = useRef({ id: answer?.id, at: -Infinity });
  const [saying, setSaying] = useState<string | undefined>();
  useEffect(() => {
    if (answer && newest.current.id !== answer.id) newest.current = { id: answer.id, at: performance.now() };
    if (!speaking) setSaying(undefined);
    else if (performance.now() - newest.current.at < AHEAD_MS) setSaying(newest.current.id);
  }, [answer, speaking]);
  return speaking && answer && answer.id === saying ? flattenMarks(answer.text) : "";
}
