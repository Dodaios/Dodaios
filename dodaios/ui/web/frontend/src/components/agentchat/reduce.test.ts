import { describe, expect, it } from "vitest";

import type { AgentChatEvent } from "@/lib/agentChatApi";
import { hideNextBlocks } from "./nextFence";
import {
  CONVERSATION_CLEARED,
  EMPTY_TIMELINE,
  reduceEvent,
  reduceEvents,
  runningTurn,
  settleApproval,
  sideThreadOf,
  stopTurnLocally,
  type ToolBlock,
  type TurnItem,
  type UserItem,
} from "./reduce";

let seq = 0;
function ev(kind: string, payload: Record<string, unknown>, persisted = true): AgentChatEvent {
  if (persisted) seq += 1;
  return { seq: persisted ? seq : 0, ts_ms: 1_000 + seq, kind, payload };
}

it("keeps spoken lines inside their call and deliberate written messages in the chat", () => {
  const timeline = reduceEvents(EMPTY_TIMELINE, [
    ev("user_message", { text: "typed" }),
    ev("user_message", { text: "spoken", voice_transcript: "call" }),
    ev("turn_started", { turn_id: "spoken", runner: "voice", voice_transcript: "call" }),
    ev("assistant_text", { turn_id: "spoken", text: "said aloud", voice_transcript: "call" }),
    ev("turn_finished", { turn_id: "spoken", voice_transcript: "call" }),
    ev("notice", { kind: "call_message", text: "The link you can keep." }),
    ev("notice", { kind: "call_recap", call_id: "call", status: "done", text: "Call recap" }),
  ]);
  expect(timeline.items).toMatchObject([{ type: "user", text: "typed" },
    { type: "notice", kind: "call_message", text: "The link you can keep." }, { type: "notice", kind: "call_recap" }]);
});

it("replays one recap per ended call and preserves its place while the next call finishes", () => {
  const recap = (call_id: string, status: string, text = "") =>
    ev("notice", { kind: "call_recap", call_id, status, text, duration_s: 27 });
  const pending = recap("first", "pending");
  const second = recap("second", "empty");
  const done = recap("first", "done", "You agreed on Thursday.");
  const timeline = reduceEvents(EMPTY_TIMELINE, [pending, second, done, done, pending]);
  expect(timeline.items).toMatchObject([
    { type: "notice", text: "You agreed on Thursday.", tsMs: pending.ts_ms, status: "done" },
    { type: "notice", tsMs: second.ts_ms, status: "empty" },
  ]);
});

describe("side threads", () => {
  const started = () => ev("notice", { kind: "side_thread_started", side_id: "s1", text: "What is the capital of Australia?" });

  it("keeps one line per side thread and writes its outcome onto it", () => {
    const open = reduceEvents(EMPTY_TIMELINE, [
      ev("user_message", { text: "Compare three desks" }),
      ev("turn_started", { turn_id: "t1" }),
      started(),
    ]);
    const line = open.items[2];
    expect(sideThreadOf(line)).toMatchObject({ id: "s1", running: true });
    // The main turn is still the running one: a side thread is not a turn of this chat.
    expect(runningTurn(open)?.id).toBe("t1");

    const closed = reduceEvent(open, ev("notice", {
      kind: "side_thread_finished", side_id: "s1", status: "done",
      text: "What is the capital of Australia?", answer: "Canberra.",
    }));
    expect(closed.items).toHaveLength(3);
    const done = closed.items[2];
    expect(done.id).toBe(line.id); // the same line, in the place where it was asked
    expect(sideThreadOf(done)).toMatchObject({ id: "s1", running: false });
    expect(done).toMatchObject({ kind: "side_thread_started", resolved: "done", data: { answer: "Canberra." } });
  });

  it("drops the line of a message that moved into the main thread", () => {
    const open = reduceEvents(EMPTY_TIMELINE, [started()]);
    const moved = reduceEvent(open, ev("notice", { kind: "side_thread_finished", side_id: "s1", status: "moved", text: "x" }));
    expect(moved.items).toEqual([]);
  });

  it("shows an outcome whose opening line was not loaded", () => {
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("notice", { kind: "side_thread_finished", side_id: "s9", status: "stopped", text: "And the weather?" }),
    ]);
    expect(tl.items).toHaveLength(1);
    expect(sideThreadOf(tl.items[0])).toMatchObject({ id: "s9", running: false });
    expect(tl.items[0]).toMatchObject({ text: "And the weather?", resolved: "stopped" });
  });
});

describe("a cleared conversation", () => {
  it("starts over at the clear: one line, and nothing from before", () => {
    const before = reduceEvents(EMPTY_TIMELINE, [
      ev("user_message", { text: "first topic" }),
      ev("turn_started", { turn_id: "t1" }),
      ev("context_usage", { turn_id: "t1", used: 1200, window: 200000, model: "m" }),
      ev("assistant_text", { turn_id: "t1", message_id: "m1", text: "an answer" }),
      ev("turn_finished", { turn_id: "t1", status: "done" }),
    ]);
    expect(before.context?.used).toBe(1200);

    const cleared = reduceEvent(before, ev(CONVERSATION_CLEARED, {}));
    expect(cleared.items).toHaveLength(1);
    expect(cleared.items[0]).toMatchObject({ type: "notice", kind: CONVERSATION_CLEARED });
    // The agent's context is empty again, and the reconnect cursor moved on.
    expect(cleared.context).toBeUndefined();
    expect(cleared.pendingApprovals).toEqual([]);
    expect(cleared.lastSeq).toBe(seq);

    const next = reduceEvents(cleared, [
      ev("user_message", { text: "second topic" }),
      ev("turn_started", { turn_id: "t2" }),
    ]);
    expect(next.items.map((item) => item.type)).toEqual(["notice", "user", "turn"]);
  });

  it("keeps the waiting line of a message queued behind the command", () => {
    const before = reduceEvents(EMPTY_TIMELINE, [
      ev("user_message", { text: "first topic" }),
      ev("turn_started", { turn_id: "t1" }),
      ev("notice", { kind: "message_queued", queue_id: "q1", text: "/clear" }),
      ev("notice", { kind: "message_queued", queue_id: "q2", text: "and then this" }),
      ev("turn_finished", { turn_id: "t1", status: "done" }),
    ]);
    const cleared = reduceEvents(before, [
      ev(CONVERSATION_CLEARED, {}),
      ev("notice", { kind: "message_dequeued", queue_id: "q1", status: "sent", turn_id: "" }),
    ]);
    expect(cleared.items.map((item) => item.type === "notice" ? item.kind : item.type)).toEqual([
      CONVERSATION_CLEARED, "message_queued",
    ]);
    expect(cleared.items[1]).toMatchObject({ text: "and then this" });
  });

  it("is the first event of a thread read again, and reads the same", () => {
    const read = reduceEvents(EMPTY_TIMELINE, [
      { seq: 5, ts_ms: 2_000, kind: CONVERSATION_CLEARED, payload: {} },
      { seq: 6, ts_ms: 2_001, kind: "session_updated", payload: { title: "", vendor_session: "", cleared_seq: 5 } },
    ]);
    expect(read.items).toHaveLength(1);
    expect(read.lastSeq).toBe(6);
  });
});

describe("agent-chat reduce", () => {
  it("shows a turn's work when its turn_started is missing from the log", () => {
    // A partly restored history: the opening message and turn_started are gone.
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("reasoning", { turn_id: "lost", message_id: "m1", text: "Reading the code" }),
      ev("tool_call", { turn_id: "lost", call_id: "c1", name: "Bash", input: { command: "ls" } }),
      ev("tool_result", { turn_id: "lost", call_id: "c1", output: "a.py" }),
      ev("assistant_text", { turn_id: "lost", message_id: "m2", text: "Fixed it." }),
      ev("turn_finished", { turn_id: "lost", status: "error", error: "The app restarted while this turn was running. Send it again." }),
      ev("user_message", { text: "Next question" }),
      ev("turn_started", { turn_id: "next" }),
      ev("assistant_text", { turn_id: "next", message_id: "m3", text: "Answer" }),
    ]);
    expect(tl.items.map((item) => item.type)).toEqual(["turn", "user", "turn"]);
    const lost = tl.items[0] as TurnItem;
    expect(lost).toMatchObject({ id: "lost", status: "error" });
    expect(lost.durationMs).not.toBeNull();
    expect(lost.blocks.map((b) => b.kind)).toEqual(["reasoning", "tool", "text"]);
  });

  it("keeps one thought when a live block opens between two snapshots of it", () => {
    const thought = "There is already a worktree that does this task.";
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("turn_started", { turn_id: "dup" }),
      ev("reasoning_started", { turn_id: "dup" }, false),
      ev("reasoning", { turn_id: "dup", message_id: "m1", text: thought, duration_ms: 9165 }),
      ev("reasoning_started", { turn_id: "dup" }, false),
      ev("reasoning", { turn_id: "dup", message_id: "m1", text: thought, duration_ms: 9169 }),
      ev("tool_call", { turn_id: "dup", call_id: "c1", name: "Grep", input: { pattern: "x" } }),
    ]);
    const turn = tl.items[0] as TurnItem;
    expect(turn.blocks.map((b) => b.kind)).toEqual(["reasoning", "tool"]);
    expect(turn.blocks[0]).toMatchObject({ text: thought, durationMs: 9169, live: false });
  });

  it("keeps the runtime's title for a run of calls under the run's last call", () => {
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("turn_started", { turn_id: "ts" }),
      ev("tool_call", { turn_id: "ts", call_id: "c1", name: "Bash", input: { command: "ls" } }),
      ev("tool_call", { turn_id: "ts", call_id: "c2", name: "Read", input: { file_path: "a.txt" } }),
      ev("tool_summary", { turn_id: "ts", summary: "Listed files and read a.txt", call_ids: ["c1", "c2"] }),
      ev("tool_summary", { turn_id: "ts", summary: "", call_ids: ["c1"] }),
    ]);
    expect((tl.items[0] as TurnItem).toolTitles).toEqual({ c2: "Listed files and read a.txt" });
  });

  it("does not open a turn for an end, a usage update or a live delta alone", () => {
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("usage_delta", { turn_id: "gone", usage: { output_tokens: 3 } }),
      ev("text_delta", { turn_id: "gone", message_id: "m", text: "partial" }, false),
      ev("turn_finished", { turn_id: "gone", status: "done" }),
    ]);
    expect(tl.items).toEqual([]);
  });

  it.each(["done", "error", "cancelled"])("preserves the first %s completion through live delivery and replay", (status) => {
    const start = ev("turn_started", { turn_id: "settled" });
    const answer = ev("assistant_text", { turn_id: "settled", text: "Fix committed locally." });
    const finish = ev("turn_finished", { turn_id: "settled", status, duration_ms: 1993344, usage: { output_tokens: 12 }, cost_usd: 0.01 });
    const late = ev("turn_finished", { turn_id: "settled", status: "error", duration_ms: 3604992, usage: {}, error: "claude-cli did not finish within 3600 s." });
    const events = [start, answer, finish, late];
    const live = events.reduce(reduceEvent, EMPTY_TIMELINE);
    const replay = reduceEvents(EMPTY_TIMELINE, events);
    expect(live).toEqual(replay);
    expect(live.items[0]).toMatchObject({ status, error: null, durationMs: 1993344, usage: { output_tokens: 12 }, costUsd: 0.01 });
    expect(live.lastSeq).toBe(late.seq);
  });

  it("closes a stopped turn at once and lets the backend's own end replace it", () => {
    const working = reduceEvents(EMPTY_TIMELINE, [
      ev("turn_started", { turn_id: "stop" }),
      ev("assistant_text", { turn_id: "stop", text: "Reading files" }),
    ]);
    const stopped = stopTurnLocally(working, "stop", 5_000);
    expect(runningTurn(stopped)).toBeNull();
    expect(stopped.items.at(-1)).toMatchObject({ status: "cancelled", provisional: true });
    expect(stopped.lastSeq).toBe(working.lastSeq);
    const confirmed = reduceEvent(stopped, ev("turn_finished", { turn_id: "stop", status: "cancelled", duration_ms: 4_200, usage: { output_tokens: 7 } }));
    const turn = confirmed.items.at(-1) as TurnItem;
    expect(turn).toMatchObject({ status: "cancelled", durationMs: 4_200, usage: { output_tokens: 7 } });
    expect(turn.provisional).toBeUndefined();
    // Settled for real now: a late duplicate changes nothing.
    expect(reduceEvent(confirmed, ev("turn_finished", { turn_id: "stop", status: "error", error: "late" })).items).toEqual(confirmed.items);
  });

  it("shows a real timeout even when partial text sounds final", () => {
    const partial = reduceEvents(EMPTY_TIMELINE, [
      ev("turn_started", { turn_id: "partial" }),
      ev("assistant_text", { turn_id: "partial", text: "Fix committed locally." }),
    ]);
    expect(runningTurn(partial)?.id).toBe("partial");
    const failed = reduceEvent(partial, ev("turn_finished", { turn_id: "partial", status: "error", error: "claude-cli did not finish within 3600 s." }));
    expect(failed.items[0]).toMatchObject({ status: "error", error: "claude-cli did not finish within 3600 s." });
  });

  it("marks the turns the team engine gave a lead, and none the person typed", () => {
    const frame = (kind: string) => `[${kind} for team Launch]\nGoal: Launch the page\nGoal id: g1. Managing turns left: 20.`;
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("user_message", { text: frame("team goal"), typed: "Launch the page" }),
      ev("user_message", { text: frame("team update"), typed: "Launch the page: 2 results" }),
      ev("user_message", { text: frame("team goal check"), typed: "Launch the page" }),
      ev("user_message", { text: frame("team goal resumed"), typed: "Launch the page" }),
      ev("user_message", { text: frame("team goal reply"), typed: "Germany" }),
      ev("user_message", { text: "I read [team update for team Launch] somewhere" }),
    ]);
    expect(tl.items.map((item) => (item.type === "user" ? item.teamEvent : "?"))).toEqual([
      undefined, "update", "check", "resumed", undefined, undefined,
    ]);
    expect(tl.items[1]).toMatchObject({ type: "user", text: "Launch the page: 2 results" });
  });

  it("folds a full turn: user line, deltas into one text block, tool call + result, finish", () => {
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("user_message", { text: "hi" }),
      ev("turn_started", { turn_id: "t1", provider: "claude-api", model: "opus", effort: "high", runner: "claude-cli" }),
      ev("text_delta", { turn_id: "t1", message_id: "m1", text: "Hel" }, false),
      ev("text_delta", { turn_id: "t1", message_id: "m1", text: "lo" }, false),
      ev("tool_call", { turn_id: "t1", call_id: "c1", name: "Read", input: { file_path: "a.py" } }),
      ev("tool_result", { turn_id: "t1", call_id: "c1", output: "print(1)", is_error: false, duration_ms: 12 }),
      ev("assistant_text", { turn_id: "t1", message_id: "m1", text: "Hello" }),
      ev("turn_finished", { turn_id: "t1", status: "done", duration_ms: 900, usage: { input_tokens: 3 } }),
    ]);
    expect(tl.items).toHaveLength(2);
    expect(tl.items[0]).toMatchObject({ type: "user", text: "hi" });
    const turn = tl.items[1] as TurnItem;
    expect(turn.status).toBe("done");
    expect(turn.blocks.map((b) => b.kind)).toEqual(["text", "tool"]);
    expect(turn.blocks[0]).toMatchObject({ kind: "text", text: "Hello" });
    expect(turn.blocks[1]).toMatchObject({ kind: "tool", name: "Read", output: "print(1)", durationMs: 12 });
    expect(turn.durationMs).toBe(900);
    expect(tl.lastSeq).toBeGreaterThan(0);
    expect(runningTurn(tl)).toBeNull();
  });

  it("a later message's repaired text replaces the start its stream lost", () => {
    // OpenClaw's bridge streams a later message from the previous bubble's
    // length on; the runner then sends the whole answer under the same id.
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("turn_started", { turn_id: "oc", provider: "ollama", model: "qwen", effort: "", runner: "openclaw-cli" }),
      ev("assistant_text", { turn_id: "oc", message_id: "a", text: "I create the file." }),
      ev("tool_call", { turn_id: "oc", call_id: "w", name: "write", input: { path: "a.txt" } }),
      ev("text_delta", { turn_id: "oc", message_id: "b", text: "a.txt now holds hello." }, false),
      ev("assistant_text", { turn_id: "oc", message_id: "b", text: "Done! The file a.txt now holds hello." }),
      ev("turn_finished", { turn_id: "oc", status: "done", duration_ms: 10 }),
    ]);
    const turn = tl.items[0] as TurnItem;
    const texts = turn.blocks.filter((b) => b.kind === "text").map((b) => (b.kind === "text" ? b.text : ""));
    expect(texts).toEqual(["I create the file.", "Done! The file a.txt now holds hello."]);
  });

  it("tracks approvals: pending until resolved, and the tool row carries the decision", () => {
    let tl = reduceEvents(EMPTY_TIMELINE, [
      ev("turn_started", { turn_id: "t2", provider: "openai", model: "", effort: "", runner: "api" }),
      ev("approval_required", { turn_id: "t2", approval_id: "a1", call_id: "c2", name: "RunCommand", input: { command: "rm x" }, summary: "rm x" }),
    ]);
    expect(tl.pendingApprovals).toHaveLength(1);
    expect(runningTurn(tl)?.id).toBe("t2");
    tl = reduceEvent(tl, ev("approval_resolved", { turn_id: "t2", approval_id: "a1", decision: "deny" }));
    expect(tl.pendingApprovals).toHaveLength(0);
    const turn = tl.items[0] as TurnItem;
    expect(turn.blocks[0]).toMatchObject({ kind: "tool", approval: { approvalId: "a1", decision: "deny" } });
  });

  it("lets the same call asking again replace its older card", () => {
    // 2026-10-06: an app restart re-asked the call under a new id; the old
    // card stayed first in line and its buttons answered 404 for ever.
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("turn_started", { turn_id: "t9" }),
      ev("tool_call", { turn_id: "t9", call_id: "c9", name: "Bash", input: { command: "ls" } }),
      ev("approval_required", { turn_id: "t9", approval_id: "old", call_id: "c9", name: "Bash", input: { command: "ls" }, summary: "ls" }),
      ev("approval_required", { turn_id: "t9", approval_id: "other", call_id: "c10", name: "Bash", input: {}, summary: "pwd" }),
      ev("approval_required", { turn_id: "t9", approval_id: "new", call_id: "c9", name: "Bash", input: { command: "ls" }, summary: "ls" }),
    ]);
    expect(tl.pendingApprovals.map((a) => a.approvalId)).toEqual(["other", "new"]);
    const row = (tl.items[0] as TurnItem).blocks.find((b): b is ToolBlock => b.kind === "tool" && b.callId === "c9");
    expect(row?.approval).toMatchObject({ approvalId: "new", decision: null });
  });

  it("stops offering approval buttons once the turn ended", () => {
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("turn_started", { turn_id: "t10" }),
      ev("approval_required", { turn_id: "t10", approval_id: "a10", call_id: "c10", name: "Bash", input: {}, summary: "ls" }),
      ev("turn_finished", { turn_id: "t10", status: "error", error: "Jarvis restarted while this turn was running." }),
    ]);
    expect(tl.pendingApprovals).toHaveLength(0);
    expect((tl.items[0] as TurnItem).blocks[0]).toMatchObject({ kind: "tool", approval: { approvalId: "a10", decision: "expired" } });
  });

  it("settles a card the backend answered before its event arrives", () => {
    let tl = reduceEvents(EMPTY_TIMELINE, [
      ev("turn_started", { turn_id: "t11" }),
      ev("approval_required", { turn_id: "t11", approval_id: "a11", call_id: "c11", name: "Bash", input: {}, summary: "ls" }),
    ]);
    tl = settleApproval(tl, "a11", "allow");
    expect(tl.pendingApprovals).toHaveLength(0);
    expect((tl.items[0] as TurnItem).blocks[0]).toMatchObject({ approval: { approvalId: "a11", decision: "allow" } });
    // The event that follows changes nothing; an unknown id is a no-op.
    const after = reduceEvent(tl, ev("approval_resolved", { turn_id: "t11", approval_id: "a11", decision: "allow" }));
    expect(after.items).toBe(tl.items);
    expect(settleApproval(after, "nope", "expired")).toBe(after);
  });

  it("returns the same object when an event changes nothing", () => {
    const tl = reduceEvents(EMPTY_TIMELINE, [ev("turn_started", { turn_id: "t3" })]);
    const same = reduceEvent(tl, ev("text_delta", { turn_id: "t3", message_id: "m", text: "" }, false));
    expect(same).toBe(tl);
    const unknownTurn = reduceEvent(tl, ev("text_delta", { turn_id: "nope", message_id: "m", text: "x" }, false));
    expect(unknownTurn.items).toBe(tl.items);
  });

  it("closes live reasoning on the finished block and exposes session patches once", () => {
    let tl = reduceEvents(EMPTY_TIMELINE, [
      ev("turn_started", { turn_id: "t4" }),
      ev("reasoning_delta", { turn_id: "t4", text: "hm" }, false),
      ev("reasoning_delta", { turn_id: "t4", text: "m" }, false),
    ]);
    expect((tl.items[0] as TurnItem).blocks[0]).toMatchObject({ kind: "reasoning", text: "hmm", live: true });
    tl = reduceEvent(tl, ev("reasoning", { turn_id: "t4", text: "hmm!", duration_ms: 400 }));
    expect((tl.items[0] as TurnItem).blocks[0]).toMatchObject({ kind: "reasoning", text: "hmm!", live: false, durationMs: 400 });
    tl = reduceEvent(tl, ev("session_updated", { permission_mode: "auto" }));
    expect(tl.sessionPatch).toEqual({ permission_mode: "auto" });
    tl = reduceEvent(tl, ev("turn_finished", { turn_id: "t4", status: "cancelled" }));
    expect(tl.sessionPatch).toBeNull();
    expect((tl.items[0] as TurnItem).status).toBe("cancelled");
  });

  it("shows redacted thinking: announced live, closed by the textless finished block", () => {
    let tl = reduceEvents(EMPTY_TIMELINE, [
      ev("turn_started", { turn_id: "t5" }),
      ev("reasoning_started", { turn_id: "t5", message_id: "m1" }, false),
    ]);
    let turn = tl.items[0] as TurnItem;
    expect(turn.blocks[0]).toMatchObject({ kind: "reasoning", text: "", live: true });
    // A second announcement for the same thought does not add a row.
    tl = reduceEvent(tl, ev("reasoning_started", { turn_id: "t5", message_id: "m1" }, false));
    expect((tl.items[0] as TurnItem).blocks).toHaveLength(1);
    tl = reduceEvent(tl, ev("reasoning", { turn_id: "t5", text: "", duration_ms: 8500 }));
    turn = tl.items[0] as TurnItem;
    expect(turn.blocks[0]).toMatchObject({ kind: "reasoning", text: "", live: false, durationMs: 8500 });
    // A textless finished block with a duration and no live row still lands.
    tl = reduceEvent(tl, ev("reasoning", { turn_id: "t5", text: "", duration_ms: 1200 }));
    expect((tl.items[0] as TurnItem).blocks).toHaveLength(2);
    // ...but one with neither text nor time is nothing.
    tl = reduceEvent(tl, ev("reasoning", { turn_id: "t5", text: "", duration_ms: 0 }));
    expect((tl.items[0] as TurnItem).blocks).toHaveLength(2);
  });

  it("grows one thought when a message's thinking arrives in several blocks", () => {
    // The CLI sends each thinking block of one message as its own event,
    // carrying everything the message thought so far (2026-10-05 thread).
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("turn_started", { turn_id: "t7" }),
      ev("reasoning", { turn_id: "t7", message_id: "m1", text: "first", duration_ms: 7595 }),
      ev("reasoning", { turn_id: "t7", message_id: "m1", text: "first\n\nsecond", duration_ms: 7597 }),
      ev("reasoning", { turn_id: "t7", message_id: "m2", text: "other message" }),
    ]);
    const turn = tl.items[0] as TurnItem;
    expect(turn.blocks).toHaveLength(2);
    expect(turn.blocks[0]).toMatchObject({ kind: "reasoning", text: "first\n\nsecond", durationMs: 7597 });
    expect(turn.blocks[1]).toMatchObject({ kind: "reasoning", text: "other message" });
  });

  it("files the action receipt of a side-effect call on its tool block", () => {
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("turn_started", { turn_id: "r1" }),
      ev("tool_call", { turn_id: "r1", call_id: "c1", name: "gmail", input: { action: "send_message" } }),
      ev("tool_result", {
        turn_id: "r1", call_id: "c1", output: "sent", is_error: false,
        receipt: { id: "abc", state: "backed", summary: "Mail sent (message m1)", link: "https://mail.google.com/mail/u/0/#all/t1" },
      }),
      ev("tool_call", { turn_id: "r1", call_id: "c2", name: "remember", input: {} }),
      ev("tool_result", { turn_id: "r1", call_id: "c2", output: "ok", receipt: { id: "def", state: "none", summary: "no external evidence", link: "" } }),
      ev("tool_call", { turn_id: "r1", call_id: "c3", name: "Read", input: {} }),
      ev("tool_result", { turn_id: "r1", call_id: "c3", output: "text" }),
    ]);
    const blocks = (tl.items[0] as TurnItem).blocks;
    expect(blocks[0]).toMatchObject({ receipt: { id: "abc", state: "backed", summary: "Mail sent (message m1)" } });
    expect(blocks[1]).toMatchObject({ receipt: { state: "none" } });
    expect((blocks[2] as { receipt?: unknown }).receipt).toBeUndefined();
  });

  it("ends a live thought when text or a tool call follows, and times tool calls from the log", () => {
    let tl = reduceEvents(EMPTY_TIMELINE, [
      ev("turn_started", { turn_id: "t6" }),
      ev("reasoning_started", { turn_id: "t6", message_id: "m1" }, false),
      ev("tool_call", { turn_id: "t6", call_id: "c1", name: "Grep", input: { pattern: "x" } }),
    ]);
    let turn = tl.items[0] as TurnItem;
    expect(turn.blocks[0]).toMatchObject({ kind: "reasoning", live: false });
    expect(turn.blocks[1]).toMatchObject({ kind: "tool", name: "Grep" });
    const callTs = (turn.blocks[1] as { startedMs: number }).startedMs;
    const result = ev("tool_result", { turn_id: "t6", call_id: "c1", output: "hit", is_error: false });
    result.ts_ms = callTs + 340;
    tl = reduceEvent(tl, result);
    turn = tl.items[0] as TurnItem;
    expect(turn.blocks[1]).toMatchObject({ kind: "tool", output: "hit", durationMs: 340 });
  });

  it("carries a turn run by the brain — the front page's Jarvis — untouched", () => {
    // The typed front page is Jarvis on a keyboard: its turns are announced
    // with runner "brain" instead of a CLI's or the API runner's name. The
    // reducer keeps the word as given; nothing here decides what it means.
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("user_message", { text: "what did I plan for today?" }),
      ev("turn_started", { turn_id: "t8", provider: "jarvis", model: "", effort: "", runner: "brain" }),
    ]);
    const turn = tl.items[1] as TurnItem;
    expect(turn.runner).toBe("brain");
    expect(turn.provider).toBe("jarvis");
    expect(runningTurn(tl)?.id).toBe("t8");
  });

  it("counts tokens live and keeps them when the finished turn brings no usage", () => {
    let tl = reduceEvents(EMPTY_TIMELINE, [
      ev("turn_started", { turn_id: "t7" }),
      ev("usage_delta", { turn_id: "t7", usage: { input_tokens: 3, output_tokens: 40 } }, false),
      ev("usage_delta", { turn_id: "t7", usage: { input_tokens: 4, output_tokens: 65 } }, false),
    ]);
    expect((tl.items[0] as TurnItem).liveUsage).toEqual({ input_tokens: 4, output_tokens: 65 });
    tl = reduceEvent(tl, ev("turn_finished", { turn_id: "t7", status: "done" }));
    const turn = tl.items[0] as TurnItem;
    expect(turn.usage).toEqual({ input_tokens: 4, output_tokens: 65 });
    expect(turn.durationMs).not.toBeNull();
  });
});

describe("a user message with files", () => {
  // A pane's chat reads the CLI's transcript, which holds the brief Jarvis
  // typed; the backend folds the person's own sentence and the file receipts
  // back in (dodaios/agentic_ide/prompt_receipts.py). The reducer shows the
  // sentence and carries the url an image can be drawn from.
  // Files sent without a sentence: `typed` is empty and `text` is the prompt
  // the model received, with the note and the file blocks written for it. The
  // bubble shows the files and none of that prompt (maintainer, 2026-11-12).
  it("shows no text for files sent without a sentence", () => {
    const prompt = [
      "Files the user attached to this message are below. Their contents are given in full.",
      '<attachment name="shot.png" kind="image" reference="shot.png">',
      "Attached to this message as an image; look at it directly.",
      "</attachment>",
    ].join("\n");
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("user_message", {
        text: prompt,
        typed: "",
        attachments: [{ name: "shot.png", kind: "image", described_by: "none" }],
      }),
    ]);
    expect(tl.items[0]).toMatchObject({ type: "user", text: "" });
    expect((tl.items[0] as { attachments: unknown[] }).attachments).toHaveLength(1);
  });

  it("keeps the text of a message whose display text is empty and has no files", () => {
    const tl = reduceEvents(EMPTY_TIMELINE, [ev("user_message", { text: "the prompt", typed: "" })]);
    expect(tl.items[0]).toMatchObject({ type: "user", text: "the prompt" });
  });

  it("shows what the person said and keeps the picture's url", () => {
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("user_message", {
        text: "## Task\nScroll the traces.\n\n## Dropped files\n### shot.png",
        typed: "scroll the traces into view",
        attachments: [
          {
            name: "shot.png",
            kind: "image",
            described_by: "none",
            url: "/api/agentic-ide/workspaces/ide_1/file?path=.jarvis%2Fdrops%2Fshot.png",
          },
          { name: "notes.md", kind: "text", described_by: "extraction" },
          { kind: "image" },
        ],
      }),
    ]);
    expect(tl.items[0]).toMatchObject({
      type: "user",
      text: "scroll the traces into view",
      attachments: [
        {
          name: "shot.png",
          kind: "image",
          describedBy: "none",
          url: "/api/agentic-ide/workspaces/ide_1/file?path=.jarvis%2Fdrops%2Fshot.png",
        },
        { name: "notes.md", kind: "text", describedBy: "extraction" },
      ],
    });
    const [, doc] = (tl.items[0] as UserItem).attachments;
    expect("url" in doc).toBe(false);
  });
});

describe("agent-chat reduce: notices", () => {
  it("folds a society result notice into a notice item the timeline can show", () => {
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("user_message", { text: "@Gmail agent answer the invoice mail" }),
      ev("notice", {
        kind: "society_result",
        agent_id: "gmail-agent",
        agent_name: "Gmail agent",
        status: "done",
        text: "Invoice answered.",
      }),
    ]);
    expect(tl.items).toHaveLength(2);
    const notice = tl.items[1];
    expect(notice.type).toBe("notice");
    if (notice.type !== "notice") throw new Error("unreachable");
    expect(notice.kind).toBe("society_result");
    expect(notice.agentName).toBe("Gmail agent");
    expect(notice.status).toBe("done");
    expect(notice.text).toBe("Invoice answered.");
  });

  it("drops an empty notice", () => {
    expect(reduceEvent(EMPTY_TIMELINE, ev("notice", {}, false))).toBe(EMPTY_TIMELINE);
  });

  it("folds a proposal notice and its resolution into one row", () => {
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("notice", {
        kind: "proposal",
        proposal_id: "p1",
        proposal_kind: "rule",
        summary: "Add a standing rule: Always answer in English.",
        payload: { text: "Always answer in English." },
        reason: "asked",
        status: "pending",
        agent_id: "mailbox",
        agent_name: "Mailbox",
        text: "Add a standing rule: Always answer in English.",
      }),
      ev("notice", {
        kind: "proposal_resolved",
        proposal_id: "p1",
        status: "applied",
        text: "standing rule added to the description",
        agent_id: "mailbox",
        agent_name: "Mailbox",
      }),
    ]);
    expect(tl.items).toHaveLength(1);
    const card = tl.items[0];
    if (card.type !== "notice") throw new Error("unreachable");
    expect(card.kind).toBe("proposal");
    expect(card.resolved).toBe("applied");
    expect(card.data.proposal_kind).toBe("rule");
    expect((card.data.payload as { text: string }).text).toBe("Always answer in English.");
    expect(card.text).toContain("standing rule added");
    // An outcome for a card this timeline never saw is still shown, as its own row.
    const orphan = reduceEvent(
      EMPTY_TIMELINE,
      ev("notice", { kind: "proposal_resolved", proposal_id: "p9", status: "rejected", text: "Rejected." }),
    );
    expect(orphan.items).toHaveLength(1);
  });

  it("keeps what an identity undo restores on the resolved card", () => {
    const previous = { name: "Nova", title: "", description: "", focus: [] };
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("notice", { kind: "proposal", proposal_id: "p2", proposal_kind: "identity",
        summary: "Become Mail Desk", payload: { name: "Mail Desk" }, status: "pending" }),
      ev("notice", { kind: "proposal_resolved", proposal_id: "p2", proposal_kind: "identity",
        status: "applied", text: "I am now Mail Desk.", previous }),
    ]);
    const card = tl.items[0];
    if (card.type !== "notice") throw new Error("unreachable");
    expect(card.resolved).toBe("applied");
    expect(card.data.previous).toEqual(previous);
  });
});

describe("mid-turn steering", () => {
  it("puts a steered message inside the turn that received it, between its steps", () => {
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("user_message", { text: "start" }),
      ev("turn_started", { turn_id: "t1" }),
      ev("assistant_text", { turn_id: "t1", message_id: "m1", text: "working" }),
      ev("user_message", { text: "also this", turn_id: "t1", steered: true }),
      ev("assistant_text", { turn_id: "t1", message_id: "m2", text: "done both" }),
    ]);
    expect(tl.items).toHaveLength(2);
    const turn = tl.items[1] as TurnItem;
    expect(turn.blocks.map((b) => (b.kind === "text" ? b.text : b.kind))).toEqual(["working", "also this", "done both"]);
    const steered = turn.blocks[1];
    expect(steered.kind === "text" && steered.id.startsWith("steer-")).toBe(true);
  });
});

describe("work handed to a coding thread", () => {
  it("adds no row for the thread's start, and keeps the notices the person must act on", () => {
    const started = reduceEvents(EMPTY_TIMELINE, [
      ev("notice", { kind: "coding_thread", thread_id: "t1", agent: "Claude Code", title: "Review the pull requests", text: "Started a Claude Code thread: Review the pull requests" }),
    ]);
    expect(started.items).toEqual([]);
    const paused = reduceEvents(EMPTY_TIMELINE, [
      ev("notice", { kind: "coding_thread_paused", thread_id: "t1", title: "Review", text: "Stopped following “Review” after 5 automatic updates." }),
    ]);
    expect(paused.items).toHaveLength(1);
  });
});

describe("memories used", () => {
  it("keeps the lines that were sent on the message, including none, and survives a replay", () => {
    const events = [
      ev("user_message", { text: "When is Lea's birthday?" }),
      ev("turn_started", { turn_id: "t1" }),
      ev("memories_used", { turn_id: "t1", lines: ["- Lea's birthday is on 14 March."] }),
      ev("user_message", { text: "And the hike?" }),
      ev("turn_started", { turn_id: "t2" }),
      ev("memories_used", { turn_id: "t2", lines: [] }),
    ];
    const live = events.reduce(reduceEvent, EMPTY_TIMELINE);
    const replay = reduceEvents(EMPTY_TIMELINE, events);
    expect(live).toEqual(replay);
    expect(live.items.filter((item) => item.type === "user")).toMatchObject([
      { text: "When is Lea's birthday?", memories: ["- Lea's birthday is on 14 March."] },
      { text: "And the hike?", memories: [] },
    ]);
  });

  it("leaves a message with no record untouched", () => {
    const timeline = reduceEvents(EMPTY_TIMELINE, [ev("user_message", { text: "hello" })]);
    expect(timeline.items[0]).not.toHaveProperty("memories");
  });

  it("does not attach a turn's lines to an earlier message", () => {
    const timeline = reduceEvents(EMPTY_TIMELINE, [
      ev("user_message", { text: "first" }),
      ev("turn_started", { turn_id: "t1" }),
      ev("memories_used", { turn_id: "t1", lines: ["- first fact"] }),
      ev("user_message", { text: "second" }),
      ev("turn_started", { turn_id: "t2" }),
      ev("memories_used", { turn_id: "t2", lines: ["- second fact"] }),
    ]);
    expect(timeline.items.filter((item) => item.type === "user")).toMatchObject([
      { text: "first", memories: ["- first fact"] },
      { text: "second", memories: ["- second fact"] },
    ]);
  });
});

describe("context window", () => {
  it("keeps the newest reading of the main agent, live and stored", () => {
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("turn_started", { turn_id: "t1" }),
      ev("usage_delta", { turn_id: "t1", usage: { input_tokens: 40_000 }, context: { used: 40_000, window: null, model: "claude-opus-5-5" } }, false),
      ev("context_usage", { turn_id: "t1", used: 41_000, window: 1_000_000, model: "claude-opus-5-5" }),
    ]);
    expect(tl.context).toEqual({ used: 41_000, window: 1_000_000, model: "claude-opus-5-5" });
    // The turn's live counter still moves as before.
    expect((tl.items.find((item) => item.type === "turn") as TurnItem).liveUsage).toEqual({ input_tokens: 40_000 });
  });

  it("keeps a known window when a live reading names none, and ignores sub-agents", () => {
    let tl = reduceEvents(EMPTY_TIMELINE, [
      ev("turn_started", { turn_id: "t1" }),
      ev("context_usage", { turn_id: "t1", used: 41_000, window: 1_000_000, model: "claude-opus-5-5" }),
    ]);
    tl = reduceEvent(tl, ev("usage_delta", { turn_id: "t1", usage: { input_tokens: 1 }, context: { used: 52_000, window: null, model: "claude-opus-5-5" } }, false));
    expect(tl.context).toEqual({ used: 52_000, window: 1_000_000, model: "claude-opus-5-5" });
    const same = reduceEvent(tl, ev("context_usage", { turn_id: "t1", agent_id: "call-1", used: 9, window: 200_000, model: "claude-haiku-5-5" }));
    expect(same.context).toEqual(tl.context);
  });
});

describe("turn_resumed", () => {
  it("reopens a previously failed turn so recovered cloud traces and final result settle cleanly", () => {
    const restarted = reduceEvents(EMPTY_TIMELINE, [
      ev("turn_started", { turn_id: "t_cloud" }),
      ev("turn_finished", {
        turn_id: "t_cloud",
        status: "error",
        duration_ms: 120_000,
        error: "The app restarted while this turn was running. Send it again.",
      }),
    ]);
    expect(runningTurn(restarted)).toBeNull();
    expect((restarted.items[0] as TurnItem).status).toBe("error");

    const resumed = reduceEvents(restarted, [
      ev("turn_resumed", { turn_id: "t_cloud" }, false),
      ev("reasoning", { turn_id: "t_cloud", message_id: "m1", text: "Cloud reasoning trace", duration_ms: 4_000 }),
      ev("assistant_text", { turn_id: "t_cloud", message_id: "m1", text: "Done in cloud" }),
    ]);
    expect(runningTurn(resumed)?.id).toBe("t_cloud");
    expect((resumed.items[0] as TurnItem).error).toBeNull();

    const done = reduceEvent(
      resumed,
      ev("turn_finished", { turn_id: "t_cloud", status: "done", duration_ms: 180_000, cost_usd: 0.25 }),
    );
    const turn = done.items[0] as TurnItem;
    expect(turn.status).toBe("done");
    expect(turn.error).toBeNull();
    expect(turn.costUsd).toBe(0.25);
    expect(turn.blocks.some((b) => b.kind === "reasoning" && b.text === "Cloud reasoning trace")).toBe(true);
  });
});

describe("the agent's suggested next message", () => {
  it("is kept for the composer, also when it arrives after its turn finished", () => {
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("user_message", { text: "rename foo" }),
      ev("turn_started", { turn_id: "ps" }),
      ev("assistant_text", { turn_id: "ps", text: "Renamed." }),
      ev("turn_finished", { turn_id: "ps", status: "done" }),
      ev("prompt_suggestion", { turn_id: "ps", text: " run the tests " }),
    ]);
    expect(tl.promptSuggestion).toBe("run the tests");
    expect(tl.items.filter((item) => item.type === "turn")).toHaveLength(1);
    expect(runningTurn(tl)).toBeNull();
  });

  it("never shows the block it is written in, also while it streams in", () => {
    const reply = "Fixed it.\n\n```jarvis-next\nrun the te";
    expect(hideNextBlocks(reply)).toBe("Fixed it.");
    expect(hideNextBlocks(`${reply}sts\n\`\`\``)).toBe("Fixed it.");
    expect(hideNextBlocks("```sh\npytest\n```")).toBe("```sh\npytest\n```");
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("turn_started", { turn_id: "ps" }),
      ev("text_delta", { turn_id: "ps", message_id: "m", text: reply }),
    ]);
    const blocks = (tl.items[0] as TurnItem).blocks;
    expect(blocks.map((b) => (b.kind === "text" ? b.text : b.kind))).toEqual(["Fixed it."]);
  });

  it("opens no turn of its own and ignores an empty one", () => {
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("prompt_suggestion", { turn_id: "gone", text: "commit this" }),
      ev("prompt_suggestion", { turn_id: "gone", text: "  " }),
    ]);
    expect(tl.items).toEqual([]);
    expect(tl.promptSuggestion).toBe("commit this");
  });

  it.each([
    ["user_message", { text: "something else" }],
    ["turn_started", { turn_id: "next" }],
    ["assistant_text", { turn_id: "ps", text: "One more thing." }],
    ["plan_ready", { turn_id: "ps", build_mode: "auto" }],
    ["question_required", { turn_id: "ps", question_id: "q", questions: [], deferred: true }],
    [CONVERSATION_CLEARED, {}],
  ])("is gone once the conversation moves on (%s)", (kind, payload) => {
    const offered = reduceEvents(EMPTY_TIMELINE, [
      ev("turn_started", { turn_id: "ps" }),
      ev("turn_finished", { turn_id: "ps", status: "done" }),
      ev("prompt_suggestion", { turn_id: "ps", text: "run the tests" }),
    ]);
    expect(offered.promptSuggestion).toBe("run the tests");
    expect(reduceEvent(offered, ev(kind, payload)).promptSuggestion).toBeUndefined();
  });
});
