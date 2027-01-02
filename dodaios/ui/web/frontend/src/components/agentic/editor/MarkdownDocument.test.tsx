import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const openExternalMock = vi.fn();
vi.mock("@/lib/openExternal", () => ({
  openExternalUrl: (...args: unknown[]) => openExternalMock(...args),
}));

import { MarkdownDocument } from "./MarkdownDocument";
import { publishSourceLine } from "./markdownScrollSync";

afterEach(() => {
  cleanup();
  openExternalMock.mockReset();
});

describe("MarkdownDocument", () => {
  it("renders front matter, GFM tables, task lists, heading slugs and GitHub alerts", () => {
    const doc = [
      "---",
      "title: Architecture",
      "---",
      "",
      "# Overview",
      "",
      "> [!NOTE]",
      "> Always verify in a worktree.",
      "",
      "- [x] Done item",
      "- [ ] Next item",
      "",
      "| Name | Status |",
      "| --- | --- |",
      "| Preview | Ready |",
    ].join("\n");

    const { container } = render(<MarkdownDocument text={doc} />);

    expect(screen.getByTestId("markdown-front-matter").textContent).toContain("title: Architecture");
    const heading = screen.getByRole("heading", { level: 1, name: "Overview" });
    expect(heading.id).toBe("overview");
    expect(container.querySelector('[data-md-alert="note"]')?.textContent).toContain("Always verify in a worktree.");
    const checkboxes = container.querySelectorAll<HTMLInputElement>('input[type="checkbox"]');
    expect(checkboxes).toHaveLength(2);
    expect(checkboxes[0].checked).toBe(true);
    expect(checkboxes[1].checked).toBe(false);
    expect(screen.getByRole("cell", { name: "Preview" })).toBeTruthy();
  });

  it("handles external links, in-document anchors, relative file links and local/remote images", () => {
    const onOpenLink = vi.fn();
    const resolveImageUrl = vi.fn((src: string) => `/api/files?path=${src}`);
    const scrollIntoView = vi.fn();

    const doc = [
      "# Install Guide",
      "",
      "[Jump](#install-guide)",
      "[External](https://example.com/docs)",
      "[Sibling](./plan.md#L12)",
      "![Diagram](./arch.png)",
      "![Remote](https://cdn.example.com/pic.png)",
    ].join("\n");

    render(<MarkdownDocument text={doc} onOpenLink={onOpenLink} resolveImageUrl={resolveImageUrl} />);

    const heading = screen.getByRole("heading", { level: 1, name: "Install Guide" });
    heading.scrollIntoView = scrollIntoView;

    fireEvent.click(screen.getByRole("link", { name: "Jump" }));
    expect(scrollIntoView).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("link", { name: "External" }));
    expect(openExternalMock).toHaveBeenCalledWith("https://example.com/docs");

    fireEvent.click(screen.getByRole("link", { name: "Sibling" }));
    expect(onOpenLink).toHaveBeenCalledWith("./plan.md#L12");

    expect(resolveImageUrl).toHaveBeenCalledWith("./arch.png");
    const localImg = screen.getByRole("img", { name: "Diagram" });
    expect(localImg.getAttribute("src")).toBe("/api/files?path=./arch.png");
    // Remote image never renders a raw <img> pointing at the external origin.
    expect(screen.queryByRole("img", { name: "Remote" })).toBeNull();
  });

  it("jumps to the 1-based source line on double-click, accounting for front matter", () => {
    const onJumpToLine = vi.fn();
    const doc = [
      "---",
      "owner: team",
      "---",
      "",
      "# Heading on line 5",
      "",
      "Paragraph on line 7.",
    ].join("\n");

    render(<MarkdownDocument text={doc} onJumpToLine={onJumpToLine} />);
    fireEvent.doubleClick(screen.getByText("Paragraph on line 7."));
    expect(onJumpToLine).toHaveBeenCalledWith(7);
  });

  it("syncs scroll position when the source editor publishes its visible line", () => {
    const fileKey = "w1\0README.md";
    const doc = "# Top\n\nParagraph 1\n\n## Middle\n\nParagraph 2";
    const { container } = render(<MarkdownDocument text={doc} syncFileKey={fileKey} />);
    const scrollHost = container.firstElementChild as HTMLElement;
    const h2 = screen.getByRole("heading", { level: 2, name: "Middle" });

    vi.spyOn(scrollHost, "getBoundingClientRect").mockReturnValue({
      top: 0, bottom: 400, left: 0, right: 600, width: 600, height: 400, x: 0, y: 0, toJSON: () => ({}),
    });
    vi.spyOn(h2, "getBoundingClientRect").mockReturnValue({
      top: 260, bottom: 290, left: 0, right: 600, width: 600, height: 30, x: 0, y: 260, toJSON: () => ({}),
    });

    act(() => publishSourceLine(fileKey, 5));
    expect(scrollHost.scrollTop).toBe(248);
  });
});
