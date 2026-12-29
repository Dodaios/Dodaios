import { expect, it } from "vitest";
import { EMPTY_TIMELINE, reduceEvents } from "@/components/agentchat/reduce";
import { TimelineCache, visibleChatItems } from "./chatHistory";

function history(text: string) {
  return reduceEvents(EMPTY_TIMELINE, [
    { kind: "user_message", seq: 1, ts_ms: 1, payload: { text } },
    { kind: "tool_result", seq: 2, ts_ms: 2, payload: { turn_id: "t", call_id: "c", output: text } },
  ]);
}

it("limits inactive transcripts by retained output, releases replaced entries and ignores oversize reads", () => {
  const cache = new TimelineCache(10);
  cache.remember("big", history("1234"));
  cache.remember("small", history("ab"));
  expect(cache.has("big")).toBe(false);
  cache.remember("small", history("c"));
  cache.remember("other", history("1234"));
  expect(cache.get("small")?.items[0]).toMatchObject({ text: "c" });
  cache.remember("huge", history("0123456789"));
  expect(cache.has("huge")).toBe(false);
  expect(cache.has("small")).toBe(true);
  cache.delete("other");
  cache.remember("third", history("1234"));
  expect(cache.has("small")).toBe(true);
});

it("uses the projection only to fill an empty opening view", () => {
  const recent = history("projected").items;
  const timeline = history("real");
  expect(visibleChatItems({ opening: true, timeline: EMPTY_TIMELINE, recent })).toBe(recent);
  expect(visibleChatItems({ opening: false, timeline: EMPTY_TIMELINE, recent })).toBe(EMPTY_TIMELINE.items);
  expect(visibleChatItems({ opening: true, timeline, recent })).toBe(timeline.items);
});
