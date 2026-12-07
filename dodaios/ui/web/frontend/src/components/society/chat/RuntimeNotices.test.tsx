import { cleanup, render, screen } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, expect, it, vi } from "vitest";

import type { NoticeItem } from "@/components/agentchat/reduce";

let NoticeLine: typeof import("./AgentChatPanel").NoticeLine;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/i18n", () => ({
    useT: () => (key: string) => (key === "society.chat.seat_switched_line" ? "{0} -> {1}" : key),
    fill: (text: string) => text,
  }));
  ({ NoticeLine } = await import("./AgentChatPanel"));
});

afterAll(() => {
  vi.doUnmock("@/i18n");
  vi.resetModules();
});

afterEach(cleanup);

function notice(kind: string, data: Record<string, unknown>, text = "English from the runtime"): NoticeItem {
  return {
    type: "notice", id: "n1", kind, text, agentName: "", agentId: "", status: "", tsMs: 1, resolved: "",
    data: { kind, ...data },
  };
}

it("says in the person's language that a runtime answer was cut off", () => {
  render(<NoticeLine item={notice("stop_reason", { stop_reason: "max_tokens", turn_id: "t1" })} />);
  const line = screen.getByTestId("stop-reason-notice");
  expect(line.textContent).toBe("society.chat.stop_reason_max_tokens");
  expect(line.getAttribute("role")).toBe("note");
});

it("falls back to the runtime's sentence for a stop reason it does not know", () => {
  render(<NoticeLine item={notice("stop_reason", { stop_reason: "something_new" })} />);
  expect(screen.getByTestId("stop-reason-notice").textContent).toBe("English from the runtime");
});

it("names the runtime a routine run did not use", () => {
  render(<NoticeLine item={notice("routine_runtime_fallback", { runtime: "hermes" })} />);
  expect(screen.getByTestId("routine-runtime-fallback").textContent).toBe("society.runtime.routine_fallback");
});

it("announces a runtime setup, the one-time Hermes prepare included", () => {
  render(<NoticeLine item={notice("runtime_setup", { runtime: "hermes", turn_id: "t1" })} />);
  expect(screen.getByTestId("runtime-setup-notice").textContent).toBe("society.runtime.setting_up_chat");
});

it("labels a routine run with the routine's name, not the first line of its prompt", () => {
  render(<NoticeLine item={notice("routine_run", { session_id: "s1", agent_id: "mail", title: "Morning inbox" }, "Read every new mail and sort it.")} />);
  const card = screen.getByRole("button");
  expect(card.textContent).toContain("Morning inbox");
  expect(card.textContent).not.toContain("Read every new mail");
});

it("says quietly that a usage limit moved the turn to the next subscription", () => {
  render(<NoticeLine item={notice("seat_switched", { from_label: "Ultra A", to_label: "Ultra B" })} />);
  expect(screen.getByTestId("seat-switched").textContent).toBe("Ultra A -> Ultra B");
});

it("draws a delegated agent's unanswered result as one line, never its report", () => {
  const item = notice("coding_result", { assignment_id: "a1" }, "Claude Code has finished: # Review of the pull requests");
  render(<NoticeLine item={{ ...item, agentName: "Claude Code", status: "completed" }} />);
  const line = screen.getByTestId("agent-result-line");
  expect(line.textContent).toBe("society.chat.agent_result_completed");
  expect(document.body.textContent).not.toContain("has finished");
});
