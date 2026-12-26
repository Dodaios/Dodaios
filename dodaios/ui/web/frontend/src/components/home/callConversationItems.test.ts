import { describe, expect, it } from "vitest";

import { THINKING_ITEM_ID, selectCallConversation, visibleCallSteps, type CallItem } from "@/components/home/callConversationItems";
import type { TranscriptLine } from "@/lib/homeTranscript";
import type { ThinkingStep } from "@/lib/thinkingSteps";

function step(id: string, patch: Partial<ThinkingStep> = {}): ThinkingStep {
  return { id, kind: "tool", labelKey: "thinking.step_tool", detail: "run_shell", status: "done", startedTs: 0, durationMs: 100, ...patch };
}

function steps(id: string, ts: number, rows: ThinkingStep[], live = false): TranscriptLine {
  return { id, who: "steps", text: "", ts, steps: rows, live, startedTs: ts, lastTs: ts };
}

function select(lines: TranscriptLine[], patch: Partial<Parameters<typeof selectCallConversation>[0]> = {}): CallItem[] {
  return selectCallConversation({ lines, liveLine: "", liveAnswer: "", active: true, thinking: false, ...patch });
}

/** A row as a short string: easier to read in an assertion than the object. */
function brief(item: CallItem): string {
  if (item.kind === "text") return `${item.speaker}:${item.text}`;
  return `steps:${item.steps.map((s) => s.id).join(",")}${item.thinking ? "+thinking" : ""}${item.live ? "!" : ""}`;
}

describe("selectCallConversation", () => {
  it("keeps every line of the call, each speaker named once per turn", () => {
    const items = select([
      { id: "u1", who: "user", text: "First question", ts: 1 },
      { id: "a1", who: "assistant", text: "First answer.", ts: 2 },
      { id: "a2", who: "assistant", text: "And a second sentence.", ts: 3 },
      { id: "u2", who: "user", text: "Second question", ts: 4 },
    ]);
    expect(items.map(brief)).toEqual([
      "user:First question", "assistant:First answer.", "assistant:And a second sentence.", "user:Second question",
    ]);
    expect(items.map((item) => item.kind === "text" && item.lead)).toEqual([true, true, false, true]);
    expect(items.map((item) => item.kind === "text" && item.current)).toEqual([false, false, false, true]);
  });

  it("places a turn's steps where they happened, between the sentences of the turn", () => {
    const items = select([
      { id: "u1", who: "user", text: "Which agents run?", ts: 1000 },
      steps("s1", 1100, [
        step("early", { startedTs: 1200 }),
        step("late", { startedTs: 2600 }),
      ]),
      { id: "a1", who: "assistant", text: "One moment.", ts: 2000, kind: "preamble" },
      { id: "a2", who: "assistant", text: "Three agents run.", ts: 3000, kind: "reply" },
    ]);
    expect(items.map(brief)).toEqual([
      "user:Which agents run?", "steps:early", "assistant:One moment.", "steps:late", "assistant:Three agents run.",
    ]);
    // The answer after the work is still the same speaker's turn: no second name.
    expect(items.filter((item) => item.kind === "text").map((item) => item.kind === "text" && item.lead)).toEqual([true, true, false]);
  });

  it("puts the running work at the end, under the sentence said before it", () => {
    const items = select([
      { id: "u1", who: "user", text: "Check it.", ts: 1000 },
      steps("s1", 1100, [step("run", { status: "active", startedTs: 2500, durationMs: undefined })], true),
      { id: "a1", who: "assistant", text: "I am checking.", ts: 2000, kind: "preamble" },
    ], { thinking: true });
    expect(items.map(brief)).toEqual(["user:Check it.", "assistant:I am checking.", "steps:run!"]);
  });

  it("gives a row to what the assistant did, not to what it thought", () => {
    const items = select([
      { id: "u1", who: "user", text: "Which agents run?", ts: 1000 },
      steps("s1", 1100, [
        step("brain", { kind: "brain", labelKey: "thinking.step_brain", startedTs: 1100 }),
        step("thought", { kind: "thought", labelKey: "thinking.step_thought", detail: "The registry is the source of truth.", startedTs: 1150 }),
        step("note", { kind: "note", labelKey: "thinking.step_update", detail: "Still looking.", startedTs: 1160 }),
        step("tool", { startedTs: 1500 }),
        step("screen", { kind: "computer", labelKey: "thinking.step_cu_observe", startedTs: 1600 }),
        step("worker", { kind: "worker", labelKey: "thinking.step_worker", startedTs: 1700 }),
      ]),
    ]);
    expect(items.map(brief)).toEqual(["user:Which agents run?", "steps:tool,screen,worker"]);
    // A note that failed explains why the turn went wrong: it is told.
    expect(visibleCallSteps([
      step("thought", { kind: "thought", detail: "private" }),
      step("failed", { kind: "note", status: "error", detail: "" }),
    ]).map((s) => s.id)).toEqual(["failed"]);
  });

  it("says thinking once: on its own before any step, and never beside a running step or the words", () => {
    const question: TranscriptLine = { id: "u1", who: "user", text: "Why?", ts: 1000 };
    const alone = select([question], { thinking: true });
    expect(alone.map(brief)).toEqual(["user:Why?", "steps:+thinking!"]);
    expect(alone[1].id).toBe(THINKING_ITEM_ID);

    const betweenSteps = select([question, steps("s1", 1100, [step("done", { startedTs: 1200 })], true)], { thinking: true });
    expect(betweenSteps.map(brief)).toEqual(["user:Why?", "steps:done+thinking!"]);

    const running = select([question, steps("s1", 1100, [step("run", { status: "active", startedTs: 1200 })], true)], { thinking: true });
    expect(running.map(brief)).toEqual(["user:Why?", "steps:run!"]);

    const answering = select([question], { thinking: true, liveAnswer: "Because" });
    expect(answering.map(brief)).toEqual(["user:Why?", "assistant:Because"]);

    // The state alone does not make a row once the call is over.
    expect(select([question], { thinking: true, active: false }).map(brief)).toEqual(["user:Why?"]);
  });

  it("leaves no empty row for a turn that has nothing to show", () => {
    const items = select([
      { id: "u1", who: "user", text: "Hello", ts: 1000 },
      steps("s1", 1100, [step("brain", { kind: "brain", status: "active" })], true),
    ]);
    expect(items.map(brief)).toEqual(["user:Hello"]);
  });

  it("adds the live words at the end and lets only the newest answer follow the voice", () => {
    const lines: TranscriptLine[] = [
      { id: "u1", who: "user", text: "hi", ts: 1 },
      { id: "a1", who: "assistant", text: "First.", ts: 2, estimatedSpokenChars: 3 },
      { id: "a2", who: "assistant", text: "Second.", ts: 3 },
    ];
    const settled = select(lines);
    expect(settled.map((item) => item.kind === "text" && [item.id, item.playbackEligible])).toEqual([
      ["u1", false], ["a1", false], ["a2", true],
    ]);
    // An interrupted line keeps the position the voice reached.
    expect(settled[1].kind === "text" && settled[1].estimatedSpokenChars).toBe(3);

    const answering = select(lines, { liveAnswer: "Third", liveAnswerSpokenChars: 2, liveAnswerLineId: "rt:1" });
    const last = answering[answering.length - 1];
    expect(last).toMatchObject({ id: "rt:1", live: true, current: true, playbackEligible: true, estimatedSpokenChars: 2, lead: false });

    const speaking = select(lines, { liveLine: "and then" });
    expect(speaking[speaking.length - 1]).toMatchObject({ speaker: "user", live: true, lead: true, playbackEligible: false });

    // Words said over an answer cut it off: they are the newest line, below it.
    const interrupted = select(lines, { liveAnswer: "Third", liveAnswerLineId: "rt:1", liveLine: "wait" });
    expect(interrupted.slice(-2).map(brief)).toEqual(["assistant:Third", "user:wait"]);
    expect(interrupted.slice(-2).map((item) => item.kind === "text" && [item.current, item.playbackEligible])).toEqual([
      [false, false], [true, false],
    ]);
    // Nothing is read aloud once the call is over.
    expect(select(lines, { active: false }).some((item) => item.kind === "text" && item.playbackEligible)).toBe(false);
  });

  it("carries content the assistant put on screen, and skips lines without words", () => {
    const items = select([
      { id: "blank", who: "assistant", text: "   ", ts: 1 },
      { id: "table", who: "assistant", text: "", ts: 2, kind: "shown", markdown: "| a | b |" },
    ]);
    expect(items).toHaveLength(1);
    expect(items[0]).toMatchObject({ id: "table", markdown: "| a | b |", playbackEligible: false });
  });
});
