import { describe, expect, it } from "vitest";
import { EMPTY_TIMELINE, reduceEvents, type TimelineItem } from "@/components/agentchat/reduce";
import { leadsInto, linksIn, threadLinks } from "./threadLinks";

describe("linksIn", () => {
  it("reads a Markdown link with its words and a bare address without any", () => {
    expect(linksIn("See the [release notes](https://example.com/notes) and https://example.com/blog/post.")).toEqual([
      { url: "https://example.com/notes", written: "release notes" },
      { url: "https://example.com/blog/post", written: "" },
    ]);
  });

  it("ends a bare address before the sentence's punctuation and a bracket it never opened", () => {
    expect(linksIn("(see https://example.com/a), then https://example.com/b!").map((link) => link.url))
      .toEqual(["https://example.com/a", "https://example.com/b"]);
    expect(linksIn("https://en.wikipedia.org/wiki/Rust_(programming_language).").map((link) => link.url))
      .toEqual(["https://en.wikipedia.org/wiki/Rust_(programming_language)"]);
    expect(linksIn("[Rust](https://en.wikipedia.org/wiki/Rust_(programming_language))")).toEqual([
      { url: "https://en.wikipedia.org/wiki/Rust_(programming_language)", written: "Rust" },
    ]);
  });

  it("keeps the words of a styled label and drops a title", () => {
    expect(linksIn('[**Preview** `build`](https://preview.example.com "the preview")')).toEqual([
      { url: "https://preview.example.com", written: "Preview build" },
    ]);
  });

  it("takes a code span that is nothing but an address, like a dev server", () => {
    expect(linksIn("The server runs on `http://localhost:5173`.")).toEqual([{ url: "http://localhost:5173", written: "" }]);
    expect(linksIn("Call `curl https://api.example.com/v1` to test.")).toEqual([]);
  });

  it("leaves out addresses in a code block, pictures and what is no web address", () => {
    const text = [
      "Config:", "```yaml", "url: https://internal.example.com/hook", "```",
      "![shot](https://example.com/shot.png)", "[mail](mailto:a@example.com) [file](src/app.ts)",
      "~~~", "https://example.com/in-tildes", "~~~", "Done: https://example.com/done",
    ].join("\n");
    expect(linksIn(text).map((link) => link.url)).toEqual(["https://example.com/done"]);
  });

  it("reads nothing after a code block that is still open", () => {
    expect(linksIn("```\nhttps://example.com/a\nstill writing")).toEqual([]);
  });
});

let seq = 0;
const event = (kind: string, payload: Record<string, unknown>) => ({ seq: (seq += 1), ts_ms: 1000 + seq, kind, payload });

function thread(...answers: string[]): TimelineItem[] {
  seq = 0;
  return reduceEvents(EMPTY_TIMELINE, answers.flatMap((text, index) => [
    event("user_message", { text: "and https://example.com/from-the-person" }),
    event("turn_started", { turn_id: `t${index}`, provider: "claude-api", model: "", effort: "high", runner: "claude-cli" }),
    event("assistant_text", { turn_id: `t${index}`, message_id: `m${index}`, text }),
    event("turn_finished", { turn_id: `t${index}`, status: "done", duration_ms: 10, usage: null, error: null }),
  ])).items;
}

describe("threadLinks", () => {
  it("lists what the agent named, the newest on top, and nothing the person wrote", () => {
    const links = threadLinks(thread("Docs: https://example.com/docs", "Preview: [the preview](https://preview.example.com/)"));
    expect(links).toEqual([
      { url: "https://preview.example.com/", written: "the preview" },
      { url: "https://example.com/docs", written: "" },
    ]);
  });

  it("lists an address once, moved up when named again, with the words it was given", () => {
    const links = threadLinks(thread(
      "[The docs](https://example.com/docs/) and https://example.com/other",
      "Again: https://example.com/docs#install",
    ));
    expect(links).toEqual([
      { url: "https://example.com/docs/", written: "The docs" },
      { url: "https://example.com/other", written: "" },
    ]);
  });

  it("is empty for a thread whose answers name no link", () => {
    expect(threadLinks(thread("All tests pass."))).toEqual([]);
  });
});

describe("leadsInto", () => {
  it("knows a pull request's own pages from another pull request", () => {
    const request = "https://github.com/owner/repo/pull/7";
    expect(leadsInto("https://github.com/owner/repo/pull/7", request)).toBe(true);
    expect(leadsInto("https://github.com/owner/repo/pull/7/files#diff", request)).toBe(true);
    expect(leadsInto("https://github.com/owner/repo/pull/70", request)).toBe(false);
    expect(leadsInto("https://github.com/owner/repo/pull/7", "")).toBe(false);
  });
});
