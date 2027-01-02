import { describe, expect, it } from "vitest";

import { EMPTY_TIMELINE, reduceEvents } from "@/components/agentchat/reduce";
import { INTERNAL_MARKS, STAMPED_MS, THREAD_EVENTS, THREAD_TITLE, expectedMarkdown } from "@/components/agentic/threads/exportThread.fixture";
import type { AgentChatEvent } from "@/lib/agentChatApi";

import { conversationMarkdown, conversationMessages, formatTimestamp, markdownFilename, type ConversationLabels } from "./conversationMarkdown";

const LABELS: ConversationLabels = { person: "You", agent: "Claude Code", attached: (files) => `Attached: ${files}` };
/** One hour east of UTC, whatever zone the test machine is in. */
const PLUS_ONE = () => 60;

function markdownOf(events: AgentChatEvent[], title = THREAD_TITLE): string {
  const messages = conversationMessages(reduceEvents(EMPTY_TIMELINE, events).items);
  return conversationMarkdown({ title, messages, labels: LABELS, zoneOffset: PLUS_ONE });
}

describe("formatTimestamp", () => {
  const moment = Date.UTC(2026, 10, 30, 22, 59, 58);

  it("names the date, the time and the zone", () => {
    expect(formatTimestamp(moment, 0)).toBe("2026-11-30 22:59:58 UTC");
    expect(formatTimestamp(moment, 60)).toBe("2026-11-30 23:59:58 UTC+01:00");
    expect(formatTimestamp(moment, -210)).toBe("2026-11-30 19:29:58 UTC-03:30");
  });

  it("moves the date with the zone", () => {
    expect(formatTimestamp(moment, 345)).toBe("2026-12-01 04:44:58 UTC+05:45");
    expect(formatTimestamp(Date.UTC(2026, 0, 1, 0, 30, 0), -60)).toBe("2025-12-31 23:30:00 UTC-01:00");
  });

  it("reads in the reader's own zone when none is named", () => {
    const here = -new Date(moment).getTimezoneOffset();
    expect(formatTimestamp(moment)).toBe(formatTimestamp(moment, here));
    expect(formatTimestamp(moment)).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} UTC(?:[+-]\d{2}:\d{2})?$/);
  });
});

describe("conversationMarkdown", () => {
  it("writes the title, then every message in order under its speaker and time", () => {
    const stamps = STAMPED_MS.map((ms) => formatTimestamp(ms, 60));
    expect(stamps[0]).toBe("2026-11-30 23:59:58 UTC+01:00");
    expect(stamps[1]).toBe("2026-12-01 00:00:03 UTC+01:00");
    expect(markdownOf(THREAD_EVENTS)).toBe(expectedMarkdown(stamps));
  });

  it("keeps a message's Markdown and its code fences as they were written", () => {
    const text = markdownOf(THREAD_EVENTS);
    expect(text).toContain("```python\nitems = [1, 2, 3]\nprint(items[::-1])  # [3, 2, 1]\n```");
    expect(text).toContain("**Note:** this makes a *copy*.");
    expect(text).toContain("~~~text\n[3, 2, 1]\n~~~");
  });

  it("leaves out everything that is no message", () => {
    const text = markdownOf(THREAD_EVENTS);
    for (const mark of INTERNAL_MARKS) expect(text).not.toContain(mark);
  });

  it("names no time for a message stored without one", () => {
    const text = markdownOf(THREAD_EVENTS);
    expect(text).toContain("\n\n## You\n\nAnd in place?\n\n");
    // Every other heading carries a full stamp; none carries a made-up one.
    const headings = text.split("\n").filter((line) => line.startsWith("## "));
    expect(headings).toHaveLength(8);
    expect(headings.filter((line) => / — \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} UTC\+01:00$/.test(line))).toHaveLength(7);
    expect(text).not.toContain("1970");
  });

  it("puts a message sent into a running turn between the agent's paragraphs", () => {
    const text = markdownOf(THREAD_EVENTS);
    const before = text.indexOf("`items.reverse()` changes the list itself.");
    const steer = text.indexOf("Show the output too.");
    const after = text.indexOf("It prints:");
    expect(before).toBeGreaterThan(0);
    expect(steer).toBeGreaterThan(before);
    expect(after).toBeGreaterThan(steer);
  });

  it("closes a code fence an interrupted answer left open", () => {
    const events: AgentChatEvent[] = [
      { seq: 1, ts_ms: 1_000, kind: "user_message", payload: { text: "Write it." } },
      { seq: 2, ts_ms: 2_000, kind: "turn_started", payload: { turn_id: "t1" } },
      { seq: 3, ts_ms: 3_000, kind: "assistant_text", payload: { turn_id: "t1", message_id: "m1", text: "Here:\n\n````ts\nconst a = `x`;\n```\nstill code" } },
      { seq: 4, ts_ms: 4_000, kind: "turn_finished", payload: { turn_id: "t1", status: "cancelled" } },
      { seq: 5, ts_ms: 5_000, kind: "user_message", payload: { text: "Go on." } },
    ];
    const text = markdownOf(events, "Fences");
    expect(text).toContain("still code\n````\n\n## You — 1970-01-01 01:00:05 UTC+01:00\n\nGo on.\n");
  });

  it("names who wrote a message on the person's behalf, and a side question with its answer", () => {
    const events: AgentChatEvent[] = [
      { seq: 1, ts_ms: 1_000, kind: "user_message", payload: { text: "Fix the build.", author: { agent_id: "lead", name: "Nova" } } },
      { seq: 2, ts_ms: 2_000, kind: "notice", payload: { kind: "aside_asked", aside_id: "a1", question: "Which branch?", text: "Which branch?" } },
      { seq: 3, ts_ms: 3_000, kind: "notice", payload: { kind: "aside_answered", aside_id: "a1", status: "done", answer: "`main`." } },
      // Nobody typed these two: a command's own turn and the team engine's wake-up.
      { seq: 4, ts_ms: 4_000, kind: "user_message", payload: { text: "/compact", origin: "control" } },
      { seq: 5, ts_ms: 5_000, kind: "user_message", payload: { text: "[team update for team Alpha] members reported" } },
    ];
    expect(markdownOf(events, "Build")).toBe([
      "# Build",
      "## Nova — 1970-01-01 01:00:01 UTC+01:00",
      "Fix the build.",
      "## You — 1970-01-01 01:00:02 UTC+01:00",
      "/btw Which branch?",
      "## Claude Code",
      "`main`.",
    ].join("\n\n") + "\n");
  });

  it("writes the title alone for a conversation without messages", () => {
    expect(markdownOf([], "  Empty\nthread ")).toBe("# Empty thread\n");
  });
});

describe("markdownFilename", () => {
  it("is the title with the .md ending", () => {
    expect(markdownFilename("Fix the login")).toBe("Fix the login.md");
  });

  it("drops what a file name may not hold", () => {
    expect(markdownFilename('a/b\\c: "d" <e> | f? *')).toBe("a b c d e f.md");
    expect(markdownFilename("..hidden. ")).toBe("hidden.md");
  });

  it("falls back to a plain word and stays short", () => {
    expect(markdownFilename(" /// ")).toBe("conversation.md");
    expect(markdownFilename("", "unterhaltung")).toBe("unterhaltung.md");
    expect(markdownFilename("x".repeat(300)).length).toBe(83);
  });
});
