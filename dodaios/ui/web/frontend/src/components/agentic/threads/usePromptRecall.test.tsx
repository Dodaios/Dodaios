import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, expect, it } from "vitest";
import { EMPTY_TIMELINE, reduceEvents } from "@/components/agentchat/reduce";
import type { AgentChatEvent } from "@/lib/agentChatApi";
import { usePromptRecall } from "./usePromptRecall";

const sent = (...payloads: Record<string, unknown>[]) => reduceEvents(EMPTY_TIMELINE, payloads.map((payload, i) =>
  ({ seq: i + 1, ts_ms: i, kind: "user_message", payload }) as AgentChatEvent)).items;
const ITEMS = sent(
  { text: "first" },
  { text: "> quoted passage\n\nsecond" },
  { text: "second" },
  { text: "go on", origin: "background" },
  { text: "from another agent", author: { agent_id: "a", name: "Nova" } },
  { text: "third\nwith two lines" },
);

function Box({ items = ITEMS }) {
  const [value, setValue] = useState("");
  const onKey = usePromptRecall(items, value, (prompt) => { setValue(prompt); return prompt; });
  return <textarea data-testid="box" value={value} onChange={(event) => setValue(event.target.value)} onKeyDown={onKey} />;
}
const box = () => screen.getByTestId("box") as HTMLTextAreaElement;
/** Presses the key and lets the caret settle; false when the box kept the browser's own behaviour. */
async function press(key: string, init: KeyboardEventInit = {}): Promise<boolean> {
  const own = fireEvent.keyDown(box(), { key, ...init });
  await act(async () => { await new Promise((done) => requestAnimationFrame(done)); });
  return !own;
}
afterEach(cleanup);

it("walks back through the person's own messages and forward to the empty box", async () => {
  render(<Box />);
  const seen: string[] = [];
  for (const key of ["ArrowUp", "ArrowUp", "ArrowUp", "ArrowUp", "ArrowDown", "ArrowDown", "ArrowDown"]) {
    expect(await press(key)).toBe(true);
    seen.push(box().value);
  }
  expect(seen).toEqual(["third\nwith two lines", "second", "first", "first", "second", "third\nwith two lines", ""]);
  expect(await press("ArrowDown")).toBe(false);
});

it("leaves the arrows alone once the message is the person's draft", async () => {
  render(<Box />);
  expect(await press("ArrowUp", { shiftKey: true })).toBe(false);
  await press("ArrowUp");
  expect(box().selectionStart).toBe(box().value.length);
  box().setSelectionRange(2, 2);
  expect(await press("ArrowUp")).toBe(false);
  fireEvent.change(box(), { target: { value: "third, changed" } });
  expect(await press("ArrowUp")).toBe(false);
  expect(box().value).toBe("third, changed");
});

it("does nothing in a thread without a message", async () => {
  render(<Box items={[]} />);
  expect(await press("ArrowUp")).toBe(false);
});
