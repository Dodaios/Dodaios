import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import type { AgentChatEvent } from "@/lib/agentChatApi";
import { AgentTimeline } from "./AgentTimeline";
import { EMPTY_TIMELINE, reduceEvent, reduceEvents, type Timeline } from "./reduce";

let seq = 0;
const event = (kind: string, payload: Record<string, unknown>): AgentChatEvent => ({
  kind, payload, seq: ++seq, ts_ms: seq * 1000,
});
const page = (id: string, title: string) => event("notice", {
  kind: "report", node_type: "data", text: title, artifact: `run__node__${id}::tasks/node/artifacts/files/chart.html`,
});
const start = () => [
  event("user_message", { text: "Make a dashboard" }),
  event("turn_started", { turn_id: "t" }),
];
const chat = (timeline: Timeline) => (
  <AgentTimeline items={timeline.items} bubbles assistantName="Dodaios" providerLabel={id => id} onDecide={() => undefined} />
);
afterEach(() => { cleanup(); seq = 0; });

it("updates one mounted node card through six notices and replays its final title", async () => {
  const events = [...start(), page("a", "Draft")];
  let timeline = reduceEvents(EMPTY_TIMELINE, events);
  const view = render(chat(timeline));
  await act(async () => { await import("@/components/nodes/NodeTypeIcon"); });
  const card = screen.getByTestId("page-card");
  for (let i = 1; i <= 5; i++) {
    const revision = page("a", `Growth ${i}`);
    events.push(revision);
    timeline = reduceEvent(timeline, revision);
    view.rerender(chat(timeline));
    expect(screen.getByTestId("page-card")).toBe(card);
    expect(card.textContent).toContain(`Growth ${i}`);
  }
  const replay = reduceEvents(EMPTY_TIMELINE, events);
  expect(replay).toEqual(timeline);
  expect(replay.items.filter(item => item.type === "notice")).toHaveLength(1);
  expect(replay.lastSeq).toBe(seq);
});

it("keeps different nodes with the same title and later requests separate", () => {
  const timeline = reduceEvents(EMPTY_TIMELINE, [
    ...start(), page("a", "Growth"), page("b", "Growth"), page("a", "Growth"),
    event("turn_finished", { turn_id: "t", status: "done" }),
    event("user_message", { text: "Revise it" }), page("a", "Updated"),
  ]);
  expect(timeline.items.filter(item => item.type === "notice")).toHaveLength(3);
  render(chat(timeline));
  expect(screen.getAllByTestId("page-card")).toHaveLength(3);
});

const picture = (n: number) =>
  `/api/outputs/chat-media-${String(n).padStart(24, "0")}/files/tasks/chat/artifacts/files/media.jpg/download?disposition=inline`;
const receipt = (n: number) => event("assistant_text", {
  turn_id: "t", message_id: `media-${n}`, media_only: true, text: `![image](<${picture(n)}>)`,
});

it("hides only automatic receipts of node inspections on replay, even across intervening calls", () => {
  const events = [...start(), page("a", "Growth")];
  for (const n of [1, 4]) {
    const call = { turn_id: "t", call_id: `check-${n}` };
    const images = [n, n + 1, n + 2];
    events.push(
      event("tool_call", { ...call, name: n === 1 ? "node" : "mcp__dodaios__node", input: { operation: "look" } }),
      event("tool_result", { ...call, output: JSON.stringify({ content: images.map(i => ({ type: "image", url: picture(i) })) }) }),
      event("tool_call", { turn_id: "t", call_id: `other-${n}`, name: "other" }),
      ...images.map(receipt),
    );
  }
  const timeline = reduceEvents(EMPTY_TIMELINE, events);
  const view = render(chat(timeline));
  expect(screen.queryAllByTestId("chat-media")).toHaveLength(0);
  expect(screen.getByTestId("page-card")).toBeTruthy();
  expect(timeline.lastSeq).toBe(seq);
  const more = reduceEvents(timeline, [
    receipt(7),
    event("assistant_text", { turn_id: "t", message_id: "explicit", text: `![Requested](<${picture(1)}>)` }),
    event("turn_finished", { turn_id: "t", status: "done" }),
  ]);
  view.rerender(chat(more));
  expect(screen.getAllByTestId("chat-media")).toHaveLength(2);
});
