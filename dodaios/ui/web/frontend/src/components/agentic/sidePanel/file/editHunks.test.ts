import { describe, expect, it } from "vitest";

import type { DiffFile } from "@/components/agentchat/toolDiff";
import { UNPLACED_HUNK_HEADER, editHunks, expandFullFileHunks, extractEditorDiff, fileEditHunks } from "./editHunks";

const edit = (lines: DiffFile["lines"]): DiffFile => ({
  path: "a.py", lines, added: 0, removed: 0, created: false, truncated: 0,
});

describe("editHunks", () => {
  it("numbers an edit by where its lines sit in the file now", () => {
    const text = "a\nb\nNEW\nd\n";
    const [hunk] = editHunks(edit([
      { kind: "ctx", text: "b" }, { kind: "del", text: "OLD" }, { kind: "add", text: "NEW" }, { kind: "ctx", text: "d" },
    ]), text);
    expect(hunk.header).toBe("@@ -2,3 +2,3 @@");
    expect(hunk.lines.map((line) => [line.kind, line.old_no, line.new_no])).toEqual([
      ["ctx", 2, 2], ["del", 3, null], ["add", null, 3], ["ctx", 4, 4],
    ]);
  });

  it("carries the shift of an earlier hunk into the old numbers below it", () => {
    const text = "x\nadded1\nadded2\ny\nz\nw\n";
    const hunks = editHunks(edit([
      { kind: "ctx", text: "x" }, { kind: "add", text: "added1" }, { kind: "add", text: "added2" },
      { kind: "gap", text: "1" },
      { kind: "ctx", text: "z" }, { kind: "del", text: "gone" }, { kind: "ctx", text: "w" },
    ]), text);
    expect(hunks[1].header).toBe("@@ -3,3 +5,2 @@");
    expect(hunks[1].lines[1]).toMatchObject({ kind: "del", old_no: 4, new_no: null });
  });

  it("draws the edit without numbers when the file no longer holds it", () => {
    const [hunk] = editHunks(edit([{ kind: "add", text: "missing" }]), "other\n");
    expect(hunk.header).toBe(UNPLACED_HUNK_HEADER);
    expect(hunk.lines[0]).toMatchObject({ old_no: null, new_no: null });
    expect(editHunks(edit([{ kind: "add", text: "missing" }]), null)[0].header).toBe(UNPLACED_HUNK_HEADER);
  });

  it("shares line placement across repeated edits without losing gaps, duplicates or missing lines", () => {
    const text = "repeat\r\na\r\nrepeat\r\nb\r\nrepeat\r\nc\r\n";
    const edits = [
      edit([{ kind: "del", text: "old" }, { kind: "ctx", text: "repeat" }, { kind: "add", text: "b" },
        { kind: "gap", text: "" }, { kind: "ctx", text: "repeat" }, { kind: "add", text: "c" },
        { kind: "gap", text: "" }, { kind: "ctx", text: "repeat" }, { kind: "add", text: "a" }]),
      edit([{ kind: "add", text: "missing" }]),
      edit([{ kind: "add", text: "repeat" }]),
    ];
    const grouped = fileEditHunks(edits, text);
    expect(grouped).toEqual(edits.map((change) => editHunks(change, text)));
    expect(grouped[0].map((hunk) => hunk.lines.at(-1)?.new_no)).toEqual([4, 6, 2]);
  });

  it("places hundreds of tool edits in a large file without changing the displayed lines", () => {
    const text = Array.from({ length: 10_000 }, (_, i) => "value " + i).join("\r\n");
    const edits = Array.from({ length: 200 }, (_, i) => edit([{ kind: "add", text: "value " + i * 49 }]));
    const groups = fileEditHunks(edits, text);
    expect(groups.map(([hunk]) => hunk.lines[0].new_no)).toEqual(edits.map((_, i) => 1 + i * 49));
  });

  it("reads a file with Windows line ends", () => {
    const [hunk] = editHunks(edit([{ kind: "add", text: "b" }]), "a\r\nb\r\n");
    expect(hunk.lines[0].new_no).toBe(2);
  });
});

describe("expandFullFileHunks", () => {
  it("fills unchanged lines before, between, and after hunks with continuous line numbers", () => {
    const text = "l1\nl2\nNEW3\nl4\nl5\nADD6\nl7\n";
    const expanded = expandFullFileHunks([
      {
        header: "@@ -3,1 +3,1 @@",
        lines: [
          { kind: "del", text: "old3", old_no: 3, new_no: null },
          { kind: "add", text: "NEW3", old_no: null, new_no: 3 },
        ],
      },
      {
        header: "@@ -6,0 +6,1 @@",
        lines: [{ kind: "add", text: "ADD6", old_no: null, new_no: 6 }],
      },
    ], text);
    expect(expanded).toHaveLength(1);
    expect(expanded[0].header).toBe("");
    expect(expanded[0].lines).toEqual([
      { kind: "ctx", text: "l1", old_no: 1, new_no: 1 },
      { kind: "ctx", text: "l2", old_no: 2, new_no: 2 },
      { kind: "del", text: "old3", old_no: 3, new_no: null },
      { kind: "add", text: "NEW3", old_no: null, new_no: 3 },
      { kind: "ctx", text: "l4", old_no: 4, new_no: 4 },
      { kind: "ctx", text: "l5", old_no: 5, new_no: 5 },
      { kind: "add", text: "ADD6", old_no: null, new_no: 6 },
      { kind: "ctx", text: "l7", old_no: 6, new_no: 7 },
    ]);
  });

  it("places pure-deletion hunks at the exact spot in the full file", () => {
    const expanded = expandFullFileHunks([{
      header: "@@ -2,1 +1,0 @@",
      lines: [{ kind: "del", text: "gone", old_no: 2, new_no: null }],
    }], "first\nthird\n");
    expect(expanded[0].lines).toEqual([
      { kind: "ctx", text: "first", old_no: 1, new_no: 1 },
      { kind: "del", text: "gone", old_no: 2, new_no: null },
      { kind: "ctx", text: "third", old_no: 3, new_no: 2 },
    ]);
  });

  it("falls back to the original hunks when a hunk is unplaced", () => {
    const raw = [{ header: UNPLACED_HUNK_HEADER, lines: [{ kind: "add" as const, text: "x", old_no: null, new_no: null }] }];
    expect(expandFullFileHunks(raw, "other\n")).toBe(raw);
  });
});

describe("extractEditorDiff", () => {
  it("extracts added lines, anchored deleted blocks, and the first changed line", () => {
    const overlay = extractEditorDiff([
      {
        header: "@@ -1,3 +1,3 @@",
        lines: [
          { kind: "ctx", text: "one", old_no: 1, new_no: 1 },
          { kind: "del", text: "old_two", old_no: 2, new_no: null },
          { kind: "add", text: "NEW_TWO", old_no: null, new_no: 2 },
          { kind: "ctx", text: "three", old_no: 3, new_no: 3 },
        ],
      },
    ]);
    expect(overlay).toEqual({
      addedLines: [2],
      deletedBlocks: [{ afterLineNumber: 1, lines: ["old_two"] }],
      firstChangedLine: 1,
    });
  });

  it("anchors top-of-file deletions at line 0", () => {
    const overlay = extractEditorDiff([
      {
        header: "@@ -1,2 +1,1 @@",
        lines: [
          { kind: "del", text: "removed_first", old_no: 1, new_no: null },
          { kind: "ctx", text: "kept", old_no: 2, new_no: 1 },
        ],
      },
    ]);
    expect(overlay).toEqual({
      addedLines: [],
      deletedBlocks: [{ afterLineNumber: 0, lines: ["removed_first"] }],
      firstChangedLine: 1,
    });
  });
});
