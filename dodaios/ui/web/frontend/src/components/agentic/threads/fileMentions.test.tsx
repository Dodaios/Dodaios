import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import {
  fileMentionLabel,
  fileMentionSpans,
  fileMentionsToLinks,
  linksToFileMentions,
  splitFileLinks,
  toRelativeMentionPath,
} from "./fileMentions";
import { MagicWordText } from "./MagicWordText";

afterEach(cleanup);

describe("inline file mentions for chat-output drags", () => {
  it("extracts basenames and deduplicates collisions", () => {
    expect(fileMentionLabel("dodaios/ui/web/frontend/src/components/agentchat/ChatMarkdown.tsx")).toBe("ChatMarkdown.tsx");
    expect(fileMentionLabel("C:\\Repo\\src\\app.ts", ["app.ts"])).toBe("app.ts 2");
    expect(fileMentionLabel("dodaios/ui/web/dist/", [])).toBe("dist");
  });

  it("relativizes paths inside cwd on both Windows and POSIX", () => {
    expect(
      toRelativeMentionPath(
        "C:\\Users\\me\\Repo\\dodaios\\ui\\ChatMarkdown.tsx",
        "C:\\Users\\me\\Repo",
      ),
    ).toBe("dodaios/ui/ChatMarkdown.tsx");
    expect(
      toRelativeMentionPath("/home/me/repo/src/index.ts", "/home/me/repo/"),
    ).toBe("src/index.ts");
    expect(
      toRelativeMentionPath("C:\\Elsewhere\\notes.md", "C:\\Users\\me\\Repo"),
    ).toBe("C:/Elsewhere/notes.md");
  });

  it("finds intact file mentions and converts them to Markdown links on send and back on recall", () => {
    const files = [
      { label: "ChatMarkdown.tsx", path: "src/components/agentchat/ChatMarkdown.tsx" },
      { label: "my notes.md", path: "C:/Users/me/My Docs/my notes.md" },
    ];
    const text = "Check @ChatMarkdown.tsx and @my notes.md please";
    const spans = fileMentionSpans(text, files);
    expect(spans.map((s) => text.slice(s.start, s.end))).toEqual(["@ChatMarkdown.tsx", "@my notes.md"]);

    const sent = fileMentionsToLinks(text, files);
    expect(sent).toBe(
      "Check [ChatMarkdown.tsx](src/components/agentchat/ChatMarkdown.tsx) and [my notes.md](<C:/Users/me/My Docs/my notes.md>) please",
    );

    const recalled = linksToFileMentions(sent);
    expect(recalled.text).toBe(text);
    expect(recalled.files).toEqual([
      { label: "ChatMarkdown.tsx", path: "src/components/agentchat/ChatMarkdown.tsx", folder: undefined },
      { label: "my notes.md", path: "C:/Users/me/My Docs/my notes.md", folder: undefined },
    ]);
  });

  it("leaves web URLs and thread links untouched when splitting or recalling file links", () => {
    const text = "See [docs](https://example.com) and [Agent](thread:12345678) and [ChatMarkdown.tsx](src/ChatMarkdown.tsx)";
    const parts = splitFileLinks(text);
    expect(parts).toEqual([
      { text: "See [docs](https://example.com) and [Agent](thread:12345678) and " },
      { label: "ChatMarkdown.tsx", path: "src/ChatMarkdown.tsx", folder: false },
    ]);
  });

  it("renders inline file mentions in MagicWordText with accent colour and file icon", () => {
    const files = [{ label: "ChatMarkdown.tsx", path: "src/ChatMarkdown.tsx" }];
    const text = "Look at @ChatMarkdown.tsx here";
    const spans = fileMentionSpans(text, files);
    render(<MagicWordText text={text} fileMentions={spans} />);
    const inline = screen.getByTestId("file-mention");
    expect(inline.className).toContain("text-accent");
    expect(inline.textContent).toBe("@ChatMarkdown.tsx");
  });
});
