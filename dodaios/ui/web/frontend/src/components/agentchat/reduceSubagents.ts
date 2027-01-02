import { clearFrame } from "./imageActivity";
import type { SubagentState, SubagentStatus, TurnBlock } from "./reduce";

/**
 * How a sub-agent's end is settled when its runner stops driving it: a turn
 * finishing, or the runner itself being switched away mid-turn. Kept beside
 * `reduce.ts` the way `reduceDraft.ts` keeps the draft cards.
 */

export function emptySubagent(startedMs: number): SubagentState {
  return {
    description: "",
    agentType: "",
    model: "",
    prompt: "",
    background: false,
    threadId: "",
    status: "running",
    summary: "",
    activity: "",
    lastTool: "",
    tokens: null,
    toolUses: null,
    durationMs: null,
    startedMs,
    finishedMs: null,
    blocks: [],
  };
}

function closeLiveBlocks(blocks: TurnBlock[], nowMs: number): TurnBlock[] {
  return blocks.some((b) => b.kind === "reasoning" && b.live)
    ? blocks.map((b) => b.kind === "reasoning" && b.live ? { ...b, live: false, durationMs: b.durationMs ?? Math.max(0, nowMs - b.startedMs) } : b)
    : blocks;
}

export function finishSubagent(sub: SubagentState, status: SubagentStatus, nowMs: number, summary = ""): SubagentState {
  return {
    ...sub, status, summary: summary || sub.summary, activity: "",
    finishedMs: sub.finishedMs ?? nowMs,
    durationMs: sub.durationMs ?? Math.max(0, nowMs - sub.startedMs),
    blocks: closeLiveBlocks(sub.blocks, nowMs).map(clearFrame),
  };
}

/**
 * A turn's end settles every sub-agent still marked working, however deep: a
 * foreground one by its call's result, a background one that never reported
 * its end as stopped — its process is gone.
 */
export function settleSubagents(blocks: TurnBlock[], nowMs: number): TurnBlock[] {
  let changed = false;
  const next = blocks.map((b) => {
    if (b.kind !== "tool" || !b.subagent) return b;
    const inner = settleSubagents(b.subagent.blocks, nowMs);
    let sub = inner === b.subagent.blocks ? b.subagent : { ...b.subagent, blocks: inner };
    if (sub.status === "running") {
      const answered = !sub.background && b.output !== null;
      sub = finishSubagent(sub, answered ? (b.isError ? "failed" : "done") : "stopped", nowMs, answered ? b.output ?? "" : "");
    }
    if (sub === b.subagent) return b;
    changed = true;
    return { ...b, subagent: sub };
  });
  return changed ? next : blocks;
}

/**
 * A runner switch kills every call the old runner still had in flight,
 * however deep: its process is gone, so no result will ever arrive for them.
 * Each keeps its empty output but carries the moment it was orphaned, so the
 * thread stops treating it as work still happening.
 */
export function abandonInFlight(blocks: TurnBlock[], nowMs: number): TurnBlock[] {
  let changed = false;
  const next = blocks.map((b) => {
    if (b.kind !== "tool") return b;
    let block = b;
    if (b.subagent) {
      const inner = abandonInFlight(b.subagent.blocks, nowMs);
      if (inner !== b.subagent.blocks) block = { ...block, subagent: { ...block.subagent!, blocks: inner } };
    }
    if (block.output === null && block.abandonedMs === undefined) {
      block = { ...block, abandonedMs: nowMs };
    }
    if (block === b) return b;
    changed = true;
    return block;
  });
  return changed ? next : blocks;
}
