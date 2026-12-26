/**
 * The call card's conversation, as the rows it draws.
 *
 * The card used to show one speaker's current turn and nothing else: the
 * question left the moment the answer began, and what the assistant did on
 * the way was never shown at all. This module turns the home transcript
 * (lib/homeTranscript) into the whole conversation in the order it happened:
 * what was said, by whom, and the work in between.
 *
 * One thing differs from the transcript's own order, on purpose: a turn's
 * steps are ONE transcript line, created when the turn opens, so everything
 * said during the turn sits after it. Drawn that way, a tool that starts
 * after a spoken "one moment" would appear above that sentence, and in a card
 * a few lines tall it would scroll out of view while it runs. Here the steps
 * are cut at every sentence of the turn and placed where they happened.
 *
 * What the assistant thought is not a row. The card says THAT it is thinking
 * (one line with an animation) and shows what it did; the thoughts themselves
 * stay in the chat's work trace, which has the room to unfold them. A call
 * card with a sentence of reasoning before every tool call would be mostly
 * reasoning.
 *
 * Pure: (transcript, live words) to rows.
 */

import { SHOWN_KIND, type TranscriptLine, type TranscriptStepsLine } from "@/lib/homeTranscript";
import type { ThinkingStep } from "@/lib/thinkingSteps";

export interface CallTextItem {
  kind: "text";
  id: string;
  speaker: "user" | "assistant";
  text: string;
  /** Still being said, or still being produced. */
  live: boolean;
  /** The first line of a speaker's run: it carries the speaker's name. */
  lead: boolean;
  /** The newest line of the conversation: the one the voice may be reading. */
  current: boolean;
  playbackEligible: boolean;
  estimatedSpokenChars?: number;
  /** Content the assistant put on screen instead of reading it out. */
  markdown?: string;
}

export interface CallActivityItem {
  kind: "activity";
  id: string;
  /** The steps worth a row: tools, the screen, workers. */
  steps: ThinkingStep[];
  /** The turn is still running and nothing was said after these steps. */
  live: boolean;
  /** The assistant is thinking and no row of its own says so. */
  thinking: boolean;
  /** From the first of these steps to the end of the last one. */
  durationMs: number;
}

export type CallItem = CallTextItem | CallActivityItem;

/** The id of the row that stands for thinking when the turn has no steps yet. */
export const THINKING_ITEM_ID = "__thinking__";

/**
 * The steps of a turn that get a row: what the assistant did. The brain call
 * is the turn itself, and a thought or a progress note is not an action; one
 * that failed is told, since it explains why the turn went wrong.
 */
export function visibleCallSteps(steps: readonly ThinkingStep[]): ThinkingStep[] {
  return steps.filter((step) => {
    if (step.kind === "brain") return false;
    if (step.kind === "thought" || step.kind === "note") return step.status === "error";
    return true;
  });
}

function spanMs(steps: readonly ThinkingStep[]): number {
  if (steps.length === 0) return 0;
  let start = Number.POSITIVE_INFINITY;
  let end = 0;
  for (const step of steps) {
    start = Math.min(start, step.startedTs);
    end = Math.max(end, step.startedTs + (step.durationMs ?? 0));
  }
  return Math.max(0, end - start);
}

export function selectCallConversation({
  lines,
  liveLine,
  liveAnswer,
  liveAnswerSpokenChars,
  liveAnswerLineId,
  active,
  thinking,
}: {
  lines: readonly TranscriptLine[];
  /** The words the person is saying right now. */
  liveLine: string;
  /** The answer as it is being produced. */
  liveAnswer: string;
  liveAnswerSpokenChars?: number | null;
  liveAnswerLineId?: string;
  /** A call is connected. */
  active: boolean;
  /** The call's state says the assistant is thinking. */
  thinking: boolean;
}): CallItem[] {
  const items: CallItem[] = [];
  // The turn whose steps are still being placed between its sentences.
  let open: { line: TranscriptStepsLine; rows: ThinkingStep[]; segment: number } | null = null;

  const place = (untilTs: number | null) => {
    if (!open) return;
    const turn = open;
    const trailing = untilTs === null;
    const steps = trailing ? turn.rows : turn.rows.filter((step) => step.startedTs <= untilTs);
    turn.rows = trailing ? [] : turn.rows.filter((step) => step.startedTs > untilTs);
    const live = trailing && turn.line.live;
    if (steps.length > 0 || live) {
      items.push({
        kind: "activity",
        id: `${turn.line.id}:${turn.segment}`,
        steps,
        live,
        thinking: false,
        durationMs: spanMs(steps),
      });
      turn.segment += 1;
    }
    if (trailing) open = null;
  };

  for (const line of lines) {
    if (line.who === "steps") {
      place(null);
      open = { line, rows: visibleCallSteps(line.steps), segment: 0 };
      continue;
    }
    const markdown = line.kind === SHOWN_KIND && line.markdown ? line.markdown : undefined;
    if (!line.text.trim() && !markdown) continue;
    if (line.who === "user") place(null);
    else place(line.ts);
    items.push({
      kind: "text",
      id: line.id,
      speaker: line.who,
      text: line.text,
      live: false,
      lead: false,
      current: false,
      playbackEligible: false,
      ...(line.who === "assistant" && line.estimatedSpokenChars !== undefined
        ? { estimatedSpokenChars: line.estimatedSpokenChars }
        : {}),
      ...(markdown ? { markdown } : {}),
    });
  }
  place(null);

  if (liveAnswer) {
    items.push({
      kind: "text", id: liveAnswerLineId || "__live-assistant__", speaker: "assistant", text: liveAnswer,
      live: true, lead: false, current: false, playbackEligible: false,
      ...(typeof liveAnswerSpokenChars === "number" ? { estimatedSpokenChars: liveAnswerSpokenChars } : {}),
    });
  }
  // Words said over an answer interrupt it: they are the newest line, and the
  // answer they cut off stays above them where the voice left it.
  if (liveLine) {
    items.push({
      kind: "text", id: "__live-user__", speaker: "user", text: liveLine,
      live: true, lead: false, current: false, playbackEligible: false,
    });
  }

  // Thinking is said once, at the end, and only while nothing else says it:
  // a running step has its own spinner, and words on the way are the answer.
  const last = items[items.length - 1];
  if (active && thinking && !liveLine && !liveAnswer) {
    if (last?.kind === "activity" && last.live) {
      last.thinking = !last.steps.some((step) => step.status === "active");
    } else {
      items.push({ kind: "activity", id: THINKING_ITEM_ID, steps: [], live: true, thinking: true, durationMs: 0 });
    }
  }

  // A turn that is live with nothing to show for it leaves no empty row.
  const shown = items.filter((item) => item.kind !== "activity" || item.steps.length > 0 || item.thinking);

  let speaker: "user" | "assistant" | null = null;
  let newest: CallTextItem | null = null;
  for (const item of shown) {
    if (item.kind !== "text") continue;
    item.lead = item.speaker !== speaker;
    speaker = item.speaker;
    newest = item;
  }
  if (newest) {
    newest.current = true;
    newest.playbackEligible = active && newest.speaker === "assistant" && !newest.markdown;
  }
  return shown;
}
