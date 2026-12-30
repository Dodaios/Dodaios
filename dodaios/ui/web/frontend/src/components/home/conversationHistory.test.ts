import { describe, expect, it } from "vitest";
import { EMPTY_TIMELINE, reduceEvents, type NoticeItem, type TimelineItem } from "@/components/agentchat/reduce";
import { conversationHistory, failedAnswer } from "./conversationHistory";

const notice = (kind: string, text = "log"): NoticeItem => ({
  type: "notice", id: kind, kind, text, agentName: "", agentId: "", status: "done",
  tsMs: 1, data: {}, resolved: "",
});
const message: Extract<TimelineItem, { type: "user" }> = { type: "user", id: "m", text: "Hello", attachments: [], tsMs: 1 };

it("only presents the person's messages, replies and calls, including messages sent during a call", () => {
  const spoken = notice("call_message", "Sent while talking");
  const call = notice("call_recap", "Summary");
  const items: TimelineItem[] = [
    message, notice("self_change"), notice("memory_tidy"),
    notice("context_compaction_failed"), notice("report"), notice("unrecognized_event"),
    notice("network_resumed"), notice("coding_result"), notice("society_result"),
    { ...message, origin: "background" }, spoken, call,
    { type: "error", id: "error", text: "provider error", tsMs: 2 },
  ];
  expect(conversationHistory(items)).toEqual([items[0], spoken, call]);
});

it("says that an answer waits for the network, only while it does", () => {
  const started = [
    { seq: 1, ts_ms: 1, kind: "user_message", payload: { text: "Say hi" } },
    { seq: 2, ts_ms: 2, kind: "turn_started", payload: { turn_id: "a" } },
    { seq: 3, ts_ms: 3, kind: "notice", payload: { kind: "network_waiting", turn_id: "a", text: "Connection lost" } },
  ];
  const shown = (...later: object[]) => conversationHistory(reduceEvents(EMPTY_TIMELINE, [...started, ...later] as never).items)
    .filter((item) => item.type === "notice").map((item) => (item as NoticeItem).kind);
  expect(shown()).toEqual(["network_waiting"]);
  expect(shown({ seq: 4, ts_ms: 4, kind: "notice", payload: { kind: "network_resumed", turn_id: "a", text: "Back" } })).toEqual([]);
  expect(shown({ seq: 4, ts_ms: 4, kind: "turn_finished", payload: { turn_id: "a", status: "cancelled" } })).toEqual([]);
});

it("drops a zero-length empty placeholder and keeps a real call without a transcript", () => {
  const empty = { ...notice("call_recap", ""), status: "empty", data: { duration_s: 0 } };
  const real = { ...empty, data: { duration_s: 52 } };
  expect(conversationHistory([empty, real])).toEqual([real]);
});

it("keeps a partial answer and excludes provider errors without altering the recorded context", () => {
  const { items } = reduceEvents(EMPTY_TIMELINE, [
    { seq: 1, ts_ms: 1, kind: "turn_started", payload: { turn_id: "a" } },
    { seq: 2, ts_ms: 2, kind: "turn_finished", payload: { turn_id: "a", status: "error", error: "quota" } },
    { seq: 3, ts_ms: 3, kind: "turn_started", payload: { turn_id: "b" } },
    { seq: 4, ts_ms: 4, kind: "assistant_text", payload: { turn_id: "b", text: "Partial answer", message_id: "x" } },
    { seq: 5, ts_ms: 5, kind: "turn_finished", payload: { turn_id: "b", status: "error", error: "offline" } },
  ]);
  const before = structuredClone(items);
  const visible = conversationHistory(items);
  expect(visible).toHaveLength(1);
  expect(visible[0]).toMatchObject({ type: "turn", error: null, blocks: [{ text: "Partial answer" }] });
  expect(items).toEqual(before);
});

it("keeps a mid-turn question and reply, and only pending requests for input", () => {
  const side = { ...notice("side_thread_started", "One more question"), resolved: "done", data: { messages: ["Answer"] } };
  const ask = notice("approval_request");
  expect(conversationHistory([side, ask, { ...ask, resolved: "declined" }])).toEqual([side, ask]);
});

describe("a message that got no answer", () => {
  const turn = (id: string, status: string, error: string | null, text = "") => [
    { kind: "turn_started", payload: { turn_id: id } },
    ...(text ? [{ kind: "assistant_text", payload: { turn_id: id, text, message_id: id } }] : []),
    { kind: "turn_finished", payload: { turn_id: id, status, error } },
  ];
  const ask = (text: string, origin?: string) => ({ kind: "user_message", payload: { text, ...(origin ? { origin } : {}) } });
  const timeline = (...events: { kind: string; payload: object }[]) =>
    reduceEvents(EMPTY_TIMELINE, events.map((event, i) => ({ seq: i + 1, ts_ms: i + 1, ...event })) as never).items;
  const shownErrors = (items: TimelineItem[]) =>
    conversationHistory(items).flatMap((item) => (item.type === "turn" && item.error !== null ? [[item.id, item.error]] : []));

  it("shows why the last answer failed", () => {
    expect(shownErrors(timeline(ask("Say hi"), ...turn("a", "error", "No API key is set for this model.")))).toEqual([
      ["a", "No API key is set for this model."],
    ]);
    // A runtime that gave no reason still leaves a mark.
    expect(shownErrors(timeline(ask("Say hi"), ...turn("a", "error", null)))).toEqual([["a", ""]]);
  });

  it("shows it below a partial answer too", () => {
    const items = timeline(ask("Say hi"), ...turn("a", "error", "offline", "Partial"));
    expect(shownErrors(items)).toEqual([["a", "offline"]]);
    expect(conversationHistory(items).at(-1)).toMatchObject({ blocks: [{ text: "Partial" }] });
  });

  it("drops the failure once the person writes again", () => {
    const failed = [ask("Say hi"), ...turn("a", "error", "offline")];
    expect(shownErrors(timeline(...failed, ask("And now?")))).toEqual([]);
    expect(shownErrors(timeline(...failed, ask("And now?"), ...turn("b", "done", null, "Hello")))).toEqual([]);
  });

  it("keeps it beside background work, whose own failures stay out", () => {
    const failed = [ask("Say hi"), ...turn("a", "error", "offline")];
    const later = [ask("A report", "background"), ...turn("b", "done", null, "Report")];
    expect(shownErrors(timeline(...failed, ...later))).toEqual([["a", "offline"]]);
    expect(shownErrors(timeline(ask("A report", "background"), ...turn("b", "error", "offline")))).toEqual([]);
  });

  it("names the message to send again", () => {
    expect(failedAnswer(timeline(ask("Say hi"), ...turn("a", "error", "offline")))).toMatchObject({
      turn: { id: "a" }, message: { text: "Say hi" },
    });
    expect(failedAnswer(timeline(ask("Say hi"), ...turn("a", "cancelled", null)))).toBeNull();
  });
});
