/**
 * A stored thread for the Markdown export's tests: three exchanges with a
 * coding agent, as the backend keeps them. It holds what an export must
 * carry (messages with Markdown and code fences, a message sent into a
 * running turn, a message without a time) beside what it must leave out
 * (the composed prompt around a file, a thought, tool calls and their
 * results, usage, a status line).
 */
import type { AgentChatEvent } from "@/lib/agentChatApi";

/** 2026-11-30 22:59:58 UTC: two seconds before midnight one hour east of UTC. */
const T0 = Date.UTC(2026, 10, 30, 22, 59, 58);
const FENCE = "```";

export const THREAD_TITLE = "Reverse a list";

/** What the agent must never have exported: each mark sits in a part that is no message. */
export const INTERNAL_MARKS = [
  "INTERNAL-FILE-BODY", "INTERNAL-THOUGHT", "INTERNAL-TOOL-INPUT", "INTERNAL-TOOL-OUTPUT",
  "INTERNAL-STATUS-LINE", "input_tokens", "cost_usd", "turn_id", "claude-fable-5-2",
];

export const THREAD_EVENTS: AgentChatEvent[] = [
  {
    seq: 1, ts_ms: T0, kind: "user_message",
    payload: {
      typed: "How do I reverse a list in Python?",
      text: "<file name=\"notes.txt\">\nINTERNAL-FILE-BODY\n</file>\n\nHow do I reverse a list in Python?",
      attachments: [{ name: "notes.txt", kind: "text", described_by: "extraction" }],
    },
  },
  { seq: 2, ts_ms: T0 + 1_000, kind: "turn_started", payload: { turn_id: "t1", provider: "claude", model: "claude-fable-5-2", effort: "high", runner: "claude-cli" } },
  { seq: 3, ts_ms: T0 + 1_500, kind: "reasoning", payload: { turn_id: "t1", text: "INTERNAL-THOUGHT: slicing is the short answer.", duration_ms: 400 } },
  { seq: 4, ts_ms: T0 + 2_000, kind: "tool_call", payload: { turn_id: "t1", call_id: "c1", name: "Bash", input: { command: "python3 -c 'INTERNAL-TOOL-INPUT'" } } },
  { seq: 5, ts_ms: T0 + 3_000, kind: "tool_result", payload: { turn_id: "t1", call_id: "c1", output: "INTERNAL-TOOL-OUTPUT", is_error: false } },
  {
    seq: 6, ts_ms: T0 + 5_000, kind: "assistant_text",
    payload: { turn_id: "t1", message_id: "m1", text: `Slice it:\n\n${FENCE}python\nitems = [1, 2, 3]\nprint(items[::-1])  # [3, 2, 1]\n${FENCE}\n\n**Note:** this makes a *copy*.` },
  },
  { seq: 7, ts_ms: T0 + 6_000, kind: "turn_finished", payload: { turn_id: "t1", status: "done", duration_ms: 5_000, usage: { input_tokens: 1234, output_tokens: 56 }, cost_usd: 0.0123 } },
  { seq: 8, ts_ms: T0 + 6_500, kind: "notice", payload: { kind: "thread_command", text: "INTERNAL-STATUS-LINE" } },
  // Stored without a time: the export names none for it.
  { seq: 9, ts_ms: 0, kind: "user_message", payload: { text: "And in place?" } },
  { seq: 10, ts_ms: T0 + 60_000, kind: "turn_started", payload: { turn_id: "t2", provider: "claude", model: "claude-fable-5-2", effort: "high", runner: "claude-cli" } },
  { seq: 11, ts_ms: T0 + 62_000, kind: "assistant_text", payload: { turn_id: "t2", message_id: "m2", text: "`items.reverse()` changes the list itself." } },
  // Sent into the running turn: the person's message between the agent's paragraphs.
  { seq: 12, ts_ms: T0 + 65_000, kind: "user_message", payload: { turn_id: "t2", steered: true, text: "Show the output too." } },
  { seq: 13, ts_ms: T0 + 66_000, kind: "tool_call", payload: { turn_id: "t2", call_id: "c2", name: "Bash", input: { command: "python3 demo.py # INTERNAL-TOOL-INPUT" } } },
  { seq: 14, ts_ms: T0 + 67_000, kind: "tool_result", payload: { turn_id: "t2", call_id: "c2", output: "[3, 2, 1] INTERNAL-TOOL-OUTPUT", is_error: false } },
  { seq: 15, ts_ms: T0 + 70_000, kind: "assistant_text", payload: { turn_id: "t2", message_id: "m3", text: "It prints:\n\n~~~text\n[3, 2, 1]\n~~~" } },
  { seq: 16, ts_ms: T0 + 71_000, kind: "assistant_text", payload: { turn_id: "t2", message_id: "m4", text: "Anything else?" } },
  { seq: 17, ts_ms: T0 + 72_000, kind: "turn_finished", payload: { turn_id: "t2", status: "done", duration_ms: 12_000, usage: { input_tokens: 2345, output_tokens: 67 }, cost_usd: 0.0234 } },
  { seq: 18, ts_ms: T0 + 120_000, kind: "user_message", payload: { text: "Thanks!" } },
  { seq: 19, ts_ms: T0 + 121_000, kind: "turn_started", payload: { turn_id: "t3", provider: "claude", model: "claude-fable-5-2", effort: "high", runner: "claude-cli" } },
  { seq: 20, ts_ms: T0 + 122_000, kind: "assistant_text", payload: { turn_id: "t3", message_id: "m5", text: "You're welcome." } },
  { seq: 21, ts_ms: T0 + 123_000, kind: "turn_finished", payload: { turn_id: "t3", status: "done", duration_ms: 2_000, usage: { input_tokens: 3456, output_tokens: 7 }, cost_usd: 0.0345 } },
];

/** The newest exchange alone: what a window holds that has not read the earlier messages. */
export const LOADED_EVENTS = THREAD_EVENTS.filter((event) => event.seq >= 18);

/** The moments the export stamps, in the order of the file. */
export const STAMPED_MS = [T0, T0 + 5_000, T0 + 62_000, T0 + 65_000, T0 + 70_000, T0 + 120_000, T0 + 122_000];

/**
 * The whole file, given the stamp of each of `STAMPED_MS`. "And in place?"
 * has no stamp: its event carries no time.
 */
export function expectedMarkdown(stamps: readonly string[]): string {
  return [
    "# Reverse a list",
    `## You — ${stamps[0]}`,
    "How do I reverse a list in Python?",
    "Attached: notes.txt",
    `## Claude Code — ${stamps[1]}`,
    `Slice it:\n\n${FENCE}python\nitems = [1, 2, 3]\nprint(items[::-1])  # [3, 2, 1]\n${FENCE}\n\n**Note:** this makes a *copy*.`,
    "## You",
    "And in place?",
    `## Claude Code — ${stamps[2]}`,
    "`items.reverse()` changes the list itself.",
    `## You — ${stamps[3]}`,
    "Show the output too.",
    `## Claude Code — ${stamps[4]}`,
    "It prints:\n\n~~~text\n[3, 2, 1]\n~~~\n\nAnything else?",
    `## You — ${stamps[5]}`,
    "Thanks!",
    `## Claude Code — ${stamps[6]}`,
    "You're welcome.",
  ].join("\n\n") + "\n";
}
