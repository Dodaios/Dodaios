import { expect, it } from "vitest";
import { commitHunks } from "./commitHunks";

it("keeps the original and new line numbers across separated changes", () => {
  const middle = Array.from({ length: 10 }, (_, n) => n + "\n").join("");
  const diff = commitHunks("old\n" + middle + "end\n", "a\nb\n" + middle + "last\n")!;
  expect(diff.added).toBe(3);
  expect(diff.removed).toBe(2);
  expect(diff.hunks.map(h => h.header)).toEqual(["@@ -1,4 +1,5 @@", "@@ -9,4 +10,4 @@"]);
  expect(diff.hunks[1].lines.at(-1)).toEqual({ kind: "add", text: "last", old_no: null, new_no: 13 });
});

it("uses zero ranges for added and deleted files without a phantom trailing line", () => {
  expect(commitHunks("", "a\nb\n")?.hunks[0].header).toBe("@@ -0,0 +1,2 @@");
  expect(commitHunks("a\n", "")?.hunks[0].header).toBe("@@ -1,1 +0,0 @@");
  expect(commitHunks("a\n", "a")?.removed).toBe(1);
  expect(commitHunks("a\n", "a\n")?.hunks).toEqual([]);
});

it("sends large rewrites to the full comparison editor", () => {
  expect(commitHunks("a\n".repeat(800), "b\n".repeat(800))).toBeNull();
});
