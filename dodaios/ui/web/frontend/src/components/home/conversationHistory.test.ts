import { expect, it } from "vitest";
import { EMPTY_TIMELINE, reduceEvents, type NoticeItem, type TimelineItem } from "@/components/agentchat/reduce";
import { conversationHistory } from "./conversationHistory";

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
