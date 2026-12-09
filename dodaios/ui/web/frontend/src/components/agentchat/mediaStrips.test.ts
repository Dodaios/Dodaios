import { describe, expect, it } from "vitest";
import { extractMarkdownImages, isDrawableImageUrl, parseMediaStrip, standaloneImageOf } from "./mediaStrips";

describe("mediaStrips helpers", () => {
  it("accepts only app-served images and safe data URIs as drawable", () => {
    expect(isDrawableImageUrl("/api/media/a.png")).toBe(true);
    expect(isDrawableImageUrl("/api/outputs/chat-media-1/files/tasks/chat/artifacts/files/media.webp/download?disposition=inline")).toBe(true);
    expect(isDrawableImageUrl("data:image/png;base64,AAAA")).toBe(true);
    // Remote URLs, videos, pages, and unarchived local paths are never strip tiles.
    expect(isDrawableImageUrl("https://example.test/a.png")).toBe(false);
    expect(isDrawableImageUrl("/api/media/clip.mp4")).toBe(false);
    expect(isDrawableImageUrl("/api/outputs/chat-media-1/files/tasks/chat/artifacts/files/media.html/download?disposition=inline")).toBe(false);
    expect(isDrawableImageUrl("C:/Users/me/logo.png")).toBe(false);
  });

  it("extracts ordered drawable images outside fenced code blocks", () => {
    const md = [
      "Intro",
      "",
      "```markdown",
      "![Ignored](/api/media/code.png)",
      "```",
      "",
      "![One](/api/media/1.png)",
      "![Remote](https://example.test/r.png)",
      "![](</api/media/2.png>)",
    ].join("\n");
    expect(extractMarkdownImages(md, "image")).toEqual([
      { src: "/api/media/1.png", label: "One" },
      { src: "/api/media/2.png", label: "image" },
    ]);
  });

  it("recognizes standalone image blocks and ignores mixed prose", () => {
    expect(standaloneImageOf("![Shot](</api/media/shot.png>)", "image")).toEqual({
      src: "/api/media/shot.png",
      label: "Shot",
    });
    expect(standaloneImageOf("Look at ![Shot](/api/media/shot.png)", "image")).toBeNull();
    expect(standaloneImageOf("![Remote](https://example.test/shot.png)", "image")).toBeNull();
  });

  it("filters malformed or unsafe entries when parsing serialized strip payloads", () => {
    const raw = JSON.stringify([
      { src: "/api/media/ok.png", label: "OK" },
      { src: "https://example.test/remote.png", label: "Remote" },
      { src: "/api/media/no-label.png", label: "  " },
    ]);
    expect(parseMediaStrip(raw, "image")).toEqual([
      { src: "/api/media/ok.png", label: "OK" },
      { src: "/api/media/no-label.png", label: "image" },
    ]);
    expect(parseMediaStrip("not-json", "image")).toEqual([]);
  });
});
