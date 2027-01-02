/**
 * A unified diff becomes files, hunks and numbered lines; a deleted file keeps
 * its old name; a removed line that itself starts with dashes stays a line.
 */
import { describe, expect, it } from "vitest";

import { parsePatch, splitHunkLines } from "./parsePatch";
import { localDiff } from "./testFixtures";

describe("parsePatch", () => {
  it("splits a patch into its files and numbers both sides", () => {
    const files = parsePatch(localDiff().patch);
    expect(files.map((f) => f.path)).toEqual(["tide/format.py", "tests/test_format.py"]);
    const [format, test] = files;
    expect(format.hunks).toHaveLength(1);
    expect(format.hunks[0].header).toBe("@@ -12,9 +12,13 @@ def format_time(moment):");
    const lines = format.hunks[0].lines;
    expect(lines[0]).toEqual({ kind: "ctx", text: "", oldNo: 12, newNo: 12 });
    expect(lines[3]).toEqual({ kind: "del", text: '    """The height as text, in metres."""', oldNo: 15, newNo: null });
    expect(lines[5]).toEqual({ kind: "add", text: '    """The height as text, in metres and in feet."""', oldNo: null, newNo: 15 });
    // The last context line carries the numbers of both files after six additions and two removals.
    expect(lines[lines.length - 1]).toEqual({ kind: "ctx", text: "def format_row(row):", oldNo: 19, newNo: 23 });
    expect(lines.filter((l) => l.kind === "add")).toHaveLength(6);
    expect(lines.filter((l) => l.kind === "del")).toHaveLength(2);
    // A new file: nine added lines, numbered from 1.
    expect(test.hunks[0].lines.map((l) => l.newNo)).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9]);
    expect(test.hunks[0].lines.every((l) => l.kind === "add" && l.oldNo === null)).toBe(true);
  });

  it("keeps the old name of a deleted file", () => {
    const files = parsePatch(
      ["diff --git a/old.txt b/old.txt", "deleted file mode 100644", "--- a/old.txt", "+++ /dev/null", "@@ -1,2 +0,0 @@", "-one", "-two"].join("\n"),
    );
    expect(files).toHaveLength(1);
    expect(files[0].path).toBe("old.txt");
    expect(files[0].hunks[0].lines.map((l) => [l.kind, l.oldNo])).toEqual([
      ["del", 1],
      ["del", 2],
    ]);
  });

  it("reads a removed line that starts with dashes as a line, not as a header", () => {
    const files = parsePatch(
      ["diff --git a/q.sql b/q.sql", "--- a/q.sql", "+++ b/q.sql", "@@ -1,2 +1,2 @@", "--- old comment", "+-- new comment", " select 1;"].join("\n"),
    );
    expect(files).toHaveLength(1);
    expect(files[0].path).toBe("q.sql");
    expect(files[0].hunks[0].lines).toEqual([
      { kind: "del", text: "-- old comment", oldNo: 1, newNo: null },
      { kind: "add", text: "-- new comment", oldNo: null, newNo: 1 },
      { kind: "ctx", text: "select 1;", oldNo: 2, newNo: 2 },
    ]);
  });

  it("marks a binary file and reads Windows line ends", () => {
    const files = parsePatch("diff --git a/logo.png b/logo.png\r\nBinary files a/logo.png and b/logo.png differ\r\n");
    expect(files).toEqual([{ path: "logo.png", hunks: [], binary: true }]);
  });

  it("gives nothing for an empty patch and survives a patch cut off in the middle", () => {
    expect(parsePatch("")).toEqual([]);
    const cut = parsePatch("diff --git a/a.ts b/a.ts\n--- a/a.ts\n+++ b/a.ts\n@@ -3,4 +3,5 @@\n keep\n+add");
    expect(cut[0].hunks[0].lines).toHaveLength(2);
  });

  it("pairs consecutive deletions and additions into side-by-side split rows", () => {
    const files = parsePatch(localDiff().patch);
    const rows = splitHunkLines(files[0].hunks[0].lines);
    const modified = rows.filter((r) => r.left?.kind === "del" && r.right?.kind === "add");
    const addedOnly = rows.filter((r) => r.left === null && r.right?.kind === "add");
    expect(modified).toHaveLength(2);
    expect(addedOnly).toHaveLength(4);
  });
});
