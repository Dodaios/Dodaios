import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { EMPTY_TIMELINE, reduceEvents } from "@/components/agentchat/reduce";
import type { AgentChatEvent } from "@/lib/agentChatApi";
import { ThreadTimeline } from "./ThreadTimeline";

/** `turns` questions and answers; `say` words the ones a test looks for. */
function thread(turns: number, say: Record<number, [question: string, answer: string]>) {
  let seq = 0;
  const event = (kind: string, payload: Record<string, unknown>) => ({ seq: ++seq, ts_ms: seq, kind, payload }) as AgentChatEvent;
  const events = Array.from({ length: turns }, (_, i) => {
    const [question, answer] = say[i] ?? ["next", "fine"];
    const turn = { turn_id: `t${i}` };
    return [
      event("user_message", { text: question }),
      event("turn_started", { ...turn, provider: "claude-api" }),
      event("tool_call", { ...turn, call_id: `c${i}`, name: "Bash", input: { command: "grep cookie" } }),
      event("tool_result", { ...turn, call_id: `c${i}`, output: "cookie" }),
      event("assistant_text", { ...turn, message_id: `m${i}`, text: answer }),
      event("turn_finished", { ...turn, status: "done", duration_ms: 5 }),
    ];
  }).flat();
  return reduceEvents(EMPTY_TIMELINE, events).items;
}

const painted = new Map<string, string[]>();
const show = (items: ReturnType<typeof thread>) => <div data-find-scope="">
  <ThreadTimeline items={items} sessionId="s1" bottomInset={0} />
  <textarea data-testid="box" />
</div>;
const press = (target: Element | Window = window, init: KeyboardEventInit = {}) =>
  fireEvent.keyDown(target, { key: "f", ctrlKey: true, ...init });
const look = (words: string) => fireEvent.change(screen.getByTestId("thread-find-input"), { target: { value: words } });
const status = () => screen.getByTestId("thread-find").querySelector("[role=status]")!.textContent;

beforeEach(() => {
  painted.clear();
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(600);
  vi.stubGlobal("Highlight", class { ranges: Range[]; constructor(...ranges: Range[]) { this.ranges = ranges; } });
  vi.stubGlobal("CSS", { ...globalThis.CSS, highlights: {
    set: (name: string, value: { ranges: Range[] }) => painted.set(name, value.ranges.map(String)),
    delete: (name: string) => painted.delete(name),
  } });
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

describe("find in conversation", () => {
  it("starts at the newest message, goes back in time and around, and marks the words", () => {
    render(show(thread(3, { 0: ["the Cookie bug", "fixed the **cookie** bug"], 2: ["and now?", "no cookie left, cookie-free"] })));
    press();
    look("cookie");
    // The commands that only mention it are folded away, so they are no hit.
    expect(status()).toBe("3 of 3");
    expect(painted.get("thread-find-current")).toEqual(["cookie", "cookie"]);
    expect(painted.get("thread-find")).toEqual(["Cookie", "cookie"]);

    const input = screen.getByTestId("thread-find-input");
    fireEvent.keyDown(input, { key: "Enter" });
    expect(status()).toBe("2 of 3");
    expect(painted.get("thread-find-current")).toEqual(["cookie"]);
    fireEvent.keyDown(input, { key: "Enter" });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(status()).toBe("3 of 3");
    fireEvent.keyDown(input, { key: "Enter", shiftKey: true });
    expect(status()).toBe("1 of 3");
    look("cookie bug"); // the bold word and the plain one after it
    expect(status()).toBe("2 of 2");
    expect(painted.get("thread-find-current")).toEqual(["cookie bug"]);
    look("nowhere");
    expect(status()).toBe("No match");
    expect(painted.size).toBe(0);
  });

  it("brings a message onto the page that the long thread had left out", () => {
    render(show(thread(90, { 1: ["zebra crossing", "ok"] })));
    act(() => undefined);
    expect(screen.queryByText("zebra crossing")).toBeNull();
    press();
    look("zebra");
    expect(screen.getByText("zebra crossing")).toBeTruthy();
    expect(painted.get("thread-find-current")).toEqual(["zebra"]);
  });

  it("stays where it is when the thread grows, and closes back to where the person was", () => {
    const view = render(show(thread(2, { 0: ["cookie", "a"], 1: ["cookie", "b"] })));
    screen.getByTestId("box").focus();
    press(screen.getByTestId("box"));
    look("cookie");
    expect(status()).toBe("2 of 2");
    view.rerender(show(thread(3, { 0: ["cookie", "a"], 1: ["cookie", "b"], 2: ["cookie", "c"] })));
    expect(status()).toBe("2 of 3");
    fireEvent.keyDown(screen.getByTestId("thread-find-input"), { key: "Escape" });
    expect(screen.queryByTestId("thread-find")).toBeNull();
    expect(painted.size).toBe(0);
    expect(document.activeElement).toBe(screen.getByTestId("box"));
  });

  it("leaves the key to a terminal, an editor, another column and other shortcuts", () => {
    render(<>{show(thread(1, {}))}<input data-testid="outside" /></>);
    const scope = document.querySelector("[data-find-scope]")!;
    const terminal = scope.appendChild(document.createElement("div"));
    terminal.className = "xterm";
    press(terminal);
    press(screen.getByTestId("outside"));
    press(window, { shiftKey: true });
    press(window, { ctrlKey: false });
    expect(screen.queryByTestId("thread-find")).toBeNull();
    terminal.remove();
    press(document.body);
    expect(screen.getByTestId("thread-find")).toBeTruthy();
  });
});
