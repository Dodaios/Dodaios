import { describe, expect, it } from "vitest";
import {
  computeVisibleStripCount,
  extractMarkdownImages,
  isDrawableImageUrl,
  parseMediaStrip,
  standaloneImageOf,
  stripTileWidth,
} from "./mediaStrips";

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

  it("keeps SVG previews out of automatic galleries", () => {
    const images = "![Drawing](/api/media/a.svg)\n![Photo](/api/media/b.png)";
    expect(extractMarkdownImages(images, "image")).toEqual([{ src: "/api/media/b.png", label: "Photo" }]);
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

  it("fills the available row width before collapsing true overflow into +N", () => {
    const square = stripTileWidth(1024, 1024);
    const wide = stripTileWidth(1920, 1080);
    const tall = stripTileWidth(1000, 2200);
    expect(square).toBe(104);
    expect(wide).toBe(183);
    expect(tall).toBe(80);

    // Standard 728 px thread column fits 5 and 6 square icons without any +N button.
    expect(computeVisibleStripCount(728, Array(5).fill(square))).toBe(5);
    expect(computeVisibleStripCount(728, Array(6).fill(square))).toBe(6);
    // 8 square icons fit 6 tiles + +2 in 728 px, and adapt down in a narrower pane.
    expect(computeVisibleStripCount(728, Array(8).fill(square))).toBe(6);
    expect(computeVisibleStripCount(420, Array(8).fill(square))).toBe(3);
    // Wide 16:9 screenshots fit 3 tiles + +N on one row in 728 px.
    expect(computeVisibleStripCount(728, Array(5).fill(wide))).toBe(3);
    // Unmeasured container falls back to the default cap.
    expect(computeVisibleStripCount(0, Array(8).fill(square))).toBe(6);
  });
});
