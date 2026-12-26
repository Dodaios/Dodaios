import { beforeEach, describe, expect, it } from "vitest";
import {
  formatFileCommentsForPrompt,
  formatLineRange,
  useFileCommentsStore,
} from "./fileComments";

beforeEach(() => {
  useFileCommentsStore.setState({ byTarget: {}, focusNonce: {} });
});

describe("fileComments store and formatter", () => {
  it("stages, updates, removes, takes, and restores comments per thread", () => {
    const store = useFileCommentsStore.getState();
    const added = store.addComment("s1", {
      filePath: "C:/Repo/src/app.ts",
      displayPath: "src/app.ts",
      folder: "C:/Repo",
      startLine: 18,
      endLine: 12,
      side: "new",
      codeSnippet: "const x = 1;",
      comment: "Rename x",
    });
    expect(added.startLine).toBe(12);
    expect(added.endLine).toBe(18);
    expect(useFileCommentsStore.getState().byTarget.s1).toHaveLength(1);

    useFileCommentsStore.getState().updateComment("s1", added.id, "Rename x to count");
    expect(useFileCommentsStore.getState().byTarget.s1[0].comment).toBe("Rename x to count");

    const taken = useFileCommentsStore.getState().takeComments("s1");
    expect(taken).toHaveLength(1);
    expect(useFileCommentsStore.getState().byTarget.s1).toBeUndefined();

    useFileCommentsStore.getState().restoreComments("s1", taken);
    expect(useFileCommentsStore.getState().byTarget.s1).toHaveLength(1);

    useFileCommentsStore.getState().removeComment("s1", added.id);
    expect(useFileCommentsStore.getState().byTarget.s1).toBeUndefined();
  });

  it("formats single-line, multi-line, deleted-line, and unplaced diff ranges", () => {
    expect(formatLineRange(5, 5)).toBe("L5");
    expect(formatLineRange(10, 14)).toBe("L10–L14");
    expect(formatLineRange(8, 8, "old")).toBe("L8 (−)");
    expect(formatLineRange(0, 0)).toBe("diff");
    expect(formatLineRange(0, 0, "old")).toBe("diff (−)");
  });

  it("formats staged comments into a clean structured prompt block", () => {
    const formatted = formatFileCommentsForPrompt(
      [
        {
          id: "c1",
          filePath: "C:/Repo/src/app.ts",
          displayPath: "src/app.ts",
          folder: "C:/Repo",
          startLine: 42,
          endLine: 44,
          side: "new",
          codeSnippet: "42 | function run() {\n43 |   return 1;\n44 | }",
          comment: "Handle empty input here",
          createdAt: 1,
        },
      ],
      "Please fix this.",
    );
    expect(formatted).toContain("[Inline File Comments]");
    expect(formatted).toContain("1. `src/app.ts` (L42–L44):");
    expect(formatted).toContain("Handle empty input here");
    expect(formatted.endsWith("Please fix this.")).toBe(true);
  });

  it("returns user text unchanged when no comments are staged", () => {
    expect(formatFileCommentsForPrompt([], "hello")).toBe("hello");
  });
});
