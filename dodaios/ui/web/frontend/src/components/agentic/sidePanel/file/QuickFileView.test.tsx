import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";

import type { DiffHunk } from "@/components/agentic/sidePanel/explorer/explorerApi";
import { QuickFileView } from "./QuickFileView";

afterEach(cleanup);

const text = ["a = 1", "b = 2000", "c = 3", "d = 4"].join("\n");
const hunks: DiffHunk[] = [{
  header: "@@ -1,4 +1,4 @@",
  lines: [
    { kind: "ctx", text: "a = 1", old_no: 1, new_no: 1 },
    { kind: "del", text: "b = 2", old_no: 2, new_no: null },
    { kind: "add", text: "b = 2000", old_no: null, new_no: 2 },
    { kind: "ctx", text: "c = 3", old_no: 3, new_no: 3 },
  ],
}];

it("shows the file with its change before the editor loads", () => {
  render(<QuickFileView text={text} hunks={hunks} label="Loading" />);
  const view = screen.getByTestId("side-file-preview");
  const added = view.querySelector('[data-n="2"]');
  expect(added?.textContent).toBe("b = 2000");
  expect(added?.className).toContain("bg-success");
  const removed = view.querySelector("[data-removed]");
  expect(removed?.textContent).toBe("b = 2");
  // The removed line sits above the line that replaced it, as in the editor.
  expect(removed?.nextElementSibling?.getAttribute("data-n")).toBe("2");
  expect(removed?.getAttribute("aria-hidden")).toBe("true");
});

it("keeps the file's own text as the view's text when nothing changed", () => {
  render(<QuickFileView text={text} hunks={null} label="Loading" />);
  expect(screen.getByTestId("side-file-preview").textContent).toBe(text);
});

it("draws a window around the target line of a huge file", () => {
  const huge = Array.from({ length: 20_000 }, (_, index) => `line ${index + 1}`).join("\n");
  render(<QuickFileView text={huge} hunks={null} line={10_000} label="Loading" />);
  const view = screen.getByTestId("side-file-preview");
  expect(view.querySelectorAll("[data-n]").length).toBe(1500);
  expect(view.querySelector('[data-n="10000"]')?.textContent).toBe("line 10000");
});
