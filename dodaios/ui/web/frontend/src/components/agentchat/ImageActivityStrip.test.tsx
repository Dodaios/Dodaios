import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { ThreadTurn } from "@/components/agentic/threads/ThreadTimeline";
import { AgentTimeline } from "./AgentTimeline";
import { EMPTY_TIMELINE, reduceEvents, stopTurnLocally, type TurnItem } from "./reduce";
import { imageActivity } from "./imageActivity";

const src = (letter: string) => "/api/outputs/chat-media-" + letter.repeat(24) + "/files/tasks/chat/artifacts/files/media.png/download?disposition=inline";
const thumb = (letter: string) => src(letter) + "&preview=chat";
const frame = "data:image/png;base64,iVBORw0KGgo=";
let sequence = 0;
const event = (kind: string, payload: Record<string, unknown> = {}) => ({
  kind, seq: kind === "image_preview" ? 0 : ++sequence, ts_ms: Date.now(),
  payload: { turn_id: "t", call_id: "a", ...payload },
});
const start = () => event("turn_started");
const inspect = () => event("tool_call", { name: "view_image", image_mode: "inspect", image_urls: [src("a"), src("b"), src("a")] });
const generate = () => event("tool_call", { name: "generate_image", image_mode: "generate", call_id: "g" });
const partial = (value = frame) => event("image_preview", { call_id: "g", frame: value });
const fold = (...events: ReturnType<typeof event>[]) => reduceEvents(EMPTY_TIMELINE, events);
const turn = (...events: ReturnType<typeof event>[]) => fold(...events).items[0] as TurnItem;
const strip = () => within(screen.getByTestId("image-activity"));
afterEach(cleanup);

it.each(["chat", "thread", "plain"])("opens the right image from %s without duplicate tiles", async surface => {
  const item = turn(start(), inspect());
  render(surface === "chat"
    ? <AgentTimeline items={[item]} pictures="files" bubbles assistantName="Test" providerLabel={id => id} onDecide={() => undefined} />
    : <ThreadTurn turn={item} tone={surface === "plain" ? "chat" : "work"} />);
  expect(strip().getAllByRole("img").map(img => img.getAttribute("src"))).toEqual([thumb("a"), thumb("b")]);
  fireEvent.click(strip().getAllByRole("button")[1]);
  const viewer = await screen.findByRole("dialog");
  expect(within(viewer).getByRole("img").getAttribute("src")).toBe(src("b"));
  fireEvent.keyDown(viewer, { key: "Escape" });
  expect(screen.queryByRole("dialog")).toBeNull();
  fireEvent.error(strip().getAllByRole("img")[0]);
  expect(strip().getAllByRole("img")[0].getAttribute("src")).toBe(src("a"));
  fireEvent.error(strip().getAllByRole("img")[0]);
  fireEvent.click(strip().getAllByRole("button")[0]);
  expect(strip().getAllByRole("img")).toHaveLength(2);
});

it("keeps the painted tile visible while opening the original and downloads full quality", () => {
  render(<ThreadTurn turn={turn(start(), inspect())} />);
  const tile = strip().getAllByRole("img")[0];
  fireEvent.load(tile);
  fireEvent.click(strip().getAllByRole("button")[0]);
  const viewer = screen.getByRole("dialog");
  const original = within(viewer).getByRole("img");
  expect(original.getAttribute("src")).toBe(src("a"));
  expect(viewer.querySelector("img[aria-hidden]")?.getAttribute("src")).toBe(thumb("a"));
  expect(within(viewer).getByTestId("chat-media-viewer-download").getAttribute("href")).toBe(src("a"));
  fireEvent.load(original);
  expect(viewer.querySelector("img[aria-hidden]")).toBeNull();
});

it("keeps the original load alive if the cached preview goes missing", () => {
  render(<ThreadTurn turn={turn(start(), inspect())} />);
  fireEvent.load(strip().getAllByRole("img")[0]);
  fireEvent.click(strip().getAllByRole("button")[0]);
  const viewer = screen.getByRole("dialog");
  fireEvent.error(viewer.querySelector("img[aria-hidden]")!);
  expect(viewer.querySelector("img[aria-hidden]")).toBeNull();
  const original = within(viewer).getByRole("img");
  expect(original.getAttribute("src")).toBe(src("a"));
  expect(original.style.opacity).not.toBe("0");
});

it.each(["work", "chat"] as const)("replaces a real draft, separates concurrent calls and drops late frames in %s", tone => {
  const events = [start(), generate()];
  const view = render(<ThreadTurn tone={tone} turn={turn(...events)} />);
  expect(strip().getByRole("status")).toBeTruthy();
  expect(strip().queryByRole("img")).toBeNull();
  events.push(inspect(), partial(), partial(frame + "A"));
  const next = frame.slice(0, -1) + "A";
  events.push(partial(next));
  view.rerender(<ThreadTurn tone={tone} turn={turn(...events)} />);
  const strips = () => screen.getAllByTestId("image-activity").map(row =>
    within(row).getAllByRole("img").map(img => img.getAttribute("src")));
  expect(strips()).toEqual(tone === "chat"
    ? [[next, thumb("a"), thumb("b")]]
    : [[thumb("a"), thumb("b")], [next]]);
  events.push(event("tool_result", { call_id: "g", output: "ok", image_urls: [src("c")] }),
    event("assistant_text", { message_id: "media-123", text: "![image](<" + src("c") + ">)" }),
    partial(), event("tool_result", { output: "ok" }), event("turn_finished", { status: "done" }));
  for (const log of [events, events.filter(e => e.seq !== 0)]) {
    view.rerender(<ThreadTurn tone={tone} turn={turn(...log)} />);
    if (tone === "work") {
      expect(screen.getAllByRole("img").map(img => img.getAttribute("src"))).toEqual([thumb("c")]);
      fireEvent.click(screen.getByTestId("thread-worked-for"));
      expect(strips()).toEqual([[thumb("a"), thumb("b")], [thumb("c")]]);
      fireEvent.click(screen.getByTestId("thread-worked-for"));
    } else {
      expect(screen.getAllByRole("img").map(img => img.getAttribute("src"))).toEqual([thumb("c"), thumb("a"), thumb("b")]);
    }
    expect(screen.queryByRole("status")).toBeNull();
  }
});

it("keeps successful reads in viewing order below their group, even during a repeat read", () => {
  const read = (call_id: string, urls: string[] = []) =>
    event("tool_call", { call_id, name: "Read", image_mode: "inspect", image_urls: urls });
  const done = (call_id: string, url: string) => event("tool_result", { call_id, output: "ok", image_urls: [url] });
  const events = [start(), read("first")];
  const view = render(<ThreadTurn turn={turn(...events)} />);
  expect(strip().getByRole("status")).toBeTruthy();
  expect(screen.queryByRole("img")).toBeNull();
  events.push(read("second"), done("second", src("b")), done("first", src("a")),
    read("missing", [src("d")]), event("tool_result", { call_id: "missing", is_error: true }),
    read("again", [src("a")]));
  view.rerender(<ThreadTurn turn={turn(...events)} />);
  const pictures = () => strip().getAllByRole("img").map(img => img.getAttribute("src"));
  expect(pictures()).toEqual([thumb("a"), thumb("b")]);
  expect(strip().queryByRole("status")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: /steps so far/i }));
  expect(screen.getByTestId("thread-steps")).toBeTruthy();
  expect(pictures()).toEqual([thumb("a"), thumb("b")]);
  expect(screen.getAllByRole("img")).toHaveLength(2);
});

it("folds inspections with their own group and keeps authored images between their captions", () => {
  const events = [start(), inspect(), event("tool_result", { output: "ok" }),
    event("assistant_text", { message_id: "note", phase: "commentary", text: "Checking the next layout." }),
    event("tool_call", { call_id: "again", name: "read_file", image_mode: "inspect" }),
    event("tool_result", { call_id: "again", output: "ok", image_urls: [src("a")] }),
    event("assistant_text", { message_id: "answer", text: "Before\n\n![Menu](" + src("a") + ")\n\nAfter" })];
  const view = render(<ThreadTurn turn={turn(...events)} />);
  const groups = screen.getAllByTestId("image-activity");
  expect(groups.map(group => within(group).getAllByRole("img").length)).toEqual([2, 1]);
  const note = screen.getByText("Checking the next layout.");
  expect(groups[0].compareDocumentPosition(note) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(groups[1].compareDocumentPosition(note) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy();
  events.push(event("turn_finished", { status: "done" }));
  view.rerender(<ThreadTurn turn={turn(...events)} />);
  expect(screen.queryByTestId("image-activity")).toBeNull();
  const answer = screen.getByRole("img", { name: "Menu" });
  expect(answer.compareDocumentPosition(screen.getByText("Before")) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy();
  expect(answer.compareDocumentPosition(screen.getByText("After")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  fireEvent.click(screen.getByTestId("thread-worked-for"));
  expect(within(screen.getByTestId("thread-worked-steps")).getAllByTestId("image-activity")).toHaveLength(2);
  expect(screen.getByRole("img", { name: "Menu" })).toBe(answer);
});

it("clears drafts on stop, cancellation, failure, and a failed tool", () => {
  const live = [start(), generate(), partial()];
  for (const ending of [event("turn_finished", { status: "cancelled" }),
    event("turn_finished", { status: "error" }), event("tool_result", { call_id: "g", is_error: true })]) {
    const item = turn(...live, ending, partial());
    expect(imageActivity(item.blocks, item.status).items).toHaveLength(0);
    expect(JSON.stringify(item)).not.toContain(frame);
  }
  expect(JSON.stringify(stopTurnLocally(fold(...live), "t", Date.now()))).not.toContain(frame);
});

it("rejects tool text, remote sources, arbitrary API URLs, malformed frames and wrong call ids", () => {
  const item = turn(start(), event("tool_call", {
    name: "view_image", image_mode: "inspect", input: { path: src("b") },
    image_urls: ["//evil.test/p.png", "/api/settings", "file:///x.png", src("a") + "&extra=1"],
  }), partial(), event("image_preview", { frame: "data:image/svg+xml;base64,YQ==" }));
  expect(imageActivity(item.blocks, item.status).items).toEqual([]);
});

it("leaves an authored picture in place and preserves unrelated media", () => {
  const item = turn(start(), generate(), event("tool_result", { call_id: "g", output: "ok", image_urls: [src("c")] }),
    event("assistant_text", { message_id: "media-1", text: "![image](<" + src("c") + ">)" }),
    event("assistant_text", { message_id: "media-2", text: "![image](<" + src("d") + ">)" }),
    event("assistant_text", { message_id: "answer", text: "![Result](" + src("c") + ")" }));
  const activity = imageActivity(item.blocks, item.status);
  expect(activity.items).toHaveLength(0);
  expect(activity.visible).toEqual([item.blocks[0], ...item.blocks.slice(2)]);
});
