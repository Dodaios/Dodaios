import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { InlineCommentComposer } from "./InlineCommentBox";

it("previews Markdown formatting without opening links or loading media from a draft", () => {
  render(
    <InlineCommentComposer
      displayPath="src/file.ts"
      startLine={4}
      endLine={4}
      onSubmit={vi.fn()}
      onCancel={vi.fn()}
    />,
  );
  const value = "**Review** [guide](/api/docs) ![draft](/api/media/a.png) <img src='/unused'>";
  fireEvent.change(screen.getByTestId("inline-comment-input"), { target: { value } });
  fireEvent.click(screen.getByTestId("inline-comment-tab-preview"));
  const preview = screen.getByTestId("inline-comment-preview");
  expect(preview.querySelector("strong")?.textContent).toBe("Review");
  expect(preview.textContent).toContain("guide");
  expect(preview.textContent).toContain("draft");
  expect(preview.querySelector("a,img,video,audio,iframe,script,object")).toBeNull();
  fireEvent.click(screen.getByTestId("inline-comment-tab-write"));
  expect((screen.getByTestId("inline-comment-input") as HTMLTextAreaElement).value).toBe(value);
});
