/**
 * The pure half of a thread's overview: what the card beside the conversation
 * lists, read from what the thread itself knows.
 *
 * - The files the agent edited, from its own tool calls (its sub-agents'
 *   too), newest first.
 * - The agent's to-do list as it stands after its newest list call.
 * - Whether the card has room beside the conversation, and how far the
 *   conversation has to move over for it.
 */

import type { PlanView } from "@/components/agentchat/agentPlan";
import type { TimelineItem, TurnBlock } from "@/components/agentchat/reduce";
import { toolDiff, type DiffFile } from "@/components/agentchat/toolDiff";

/** One file the thread's agent edited, with every change it made to it. */
export interface EditedFile {
  /** The path as the tool named it: absolute, or relative to the thread's folder. */
  path: string;
  added: number;
  removed: number;
  /** Its changes in the order they were made. */
  files: DiffFile[];
  /** When the agent last changed it. */
  atMs: number;
}

/**
 * A call's diff is read once: a block keeps its identity until it changes, and
 * a streaming answer must not parse every earlier edit again.
 */
const DIFFS = new WeakMap<object, DiffFile[] | null>();

function diffOf(block: Extract<TurnBlock, { kind: "tool" }>): DiffFile[] | null {
  const known = DIFFS.get(block);
  if (known !== undefined) return known;
  const diff = toolDiff(block.name, block.input, block.output);
  DIFFS.set(block, diff);
  return diff;
}

/** One slash kind and no "./" in front, so the same file named twice is one row. */
function pathKey(path: string): string {
  return path.trim().replace(/\\/g, "/").replace(/^\.\//, "");
}

function collect(blocks: readonly TurnBlock[], byPath: Map<string, EditedFile>): void {
  for (const block of blocks) {
    if (block.kind !== "tool") continue;
    // A sub-agent's edits are the thread's work too.
    if (block.subagent?.blocks.length) collect(block.subagent.blocks, byPath);
    if (block.isError || block.output === null) continue;
    for (const file of diffOf(block) ?? []) {
      if (!file.path) continue;
      const key = pathKey(file.path);
      const row = byPath.get(key) ?? { path: file.path, added: 0, removed: 0, files: [], atMs: 0 };
      row.added += file.added;
      row.removed += file.removed;
      row.files.push(file);
      row.atMs = Math.max(row.atMs, block.startedMs);
      byPath.set(key, row);
    }
  }
}

/** Every file the thread's agent edited, the one it changed last on top. */
export function editedFiles(items: readonly TimelineItem[]): EditedFile[] {
  const byPath = new Map<string, EditedFile>();
  for (const item of items) if (item.type === "turn") collect(item.blocks, byPath);
  return [...byPath.values()].sort((a, b) => b.atMs - a.atMs);
}

/** Lines added and removed across the edited files. */
export function editedTotals(files: readonly EditedFile[]): { added: number; removed: number } {
  return files.reduce((sum, file) => ({ added: sum.added + file.added, removed: sum.removed + file.removed }), { added: 0, removed: 0 });
}

/** The to-do list as it stands now: the list after the agent's newest list call, or null without one. */
export function currentPlan(views: ReadonlyMap<string, PlanView>): PlanView | null {
  let last: PlanView | null = null;
  for (const view of views.values()) last = view;
  return last && last.items.length > 0 ? last : null;
}

/** The last part of a folder's path: the name a person knows it by. */
export function folderName(folder: string): string {
  const parts = folder.replace(/\\/g, "/").split("/").filter(Boolean);
  return parts[parts.length - 1] ?? "";
}

/** The card's own width (`w-72`). */
export const OVERVIEW_WIDTH_PX = 288;
/** The card with the gap to the conversation and the margin to the column's edge. */
export const OVERVIEW_SPACE_PX = OVERVIEW_WIDTH_PX + 24;
/** The conversation's widest measure (`max-w-3xl`). */
const CONVERSATION_PX = 768;
/** Below this width a conversation beside the card is too narrow to read. */
const NARROWEST_CONVERSATION_PX = 520;

export interface OverviewFit {
  /** The card stands beside the conversation; false = it only opens over it, from its button. */
  beside: boolean;
  /** How far the conversation and the composer move over on the right, in pixels. */
  inset: number;
}

/**
 * How the card fits a thread column of this width.
 *
 * A wide column keeps the conversation in its middle and the card in the free
 * margin. A narrower one moves the conversation over just as far as the card
 * needs. A column that would leave the conversation too narrow keeps it whole:
 * the card then opens over it instead.
 */
export function overviewFit(width: number): OverviewFit {
  if (width - OVERVIEW_SPACE_PX < NARROWEST_CONVERSATION_PX) return { beside: false, inset: 0 };
  const needed = 2 * OVERVIEW_SPACE_PX + CONVERSATION_PX - width;
  return { beside: true, inset: Math.max(0, Math.min(OVERVIEW_SPACE_PX, Math.round(needed))) };
}
