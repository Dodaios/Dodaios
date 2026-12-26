/*
 * What a coding tool call turns into on screen.
 *
 * The claim under test is not "a diff was produced" but "the lines that did
 * not move stayed grey": a change is readable exactly to the degree that the
 * unchanged code around it is visibly unchanged. Every CLI spells its
 * arguments differently, so each vocabulary gets its own case.
 */
import { describe, expect, it } from "vitest";

import { diffStat, isDiffTool, parsePatchText, toolDiff } from "./toolDiff";

/** The diff as one string, the way a reader sees it: "-old", "+new", " ctx". */
function render(lines: Array<{ kind: string; text: string }>): string {
  return lines
    .map((l) =>
      l.kind === "add" ? `+${l.text}` : l.kind === "del" ? `-${l.text}` : l.kind === "gap" ? "…" : ` ${l.text}`,
    )
    .join("\n");
}

describe("which calls carry a diff", () => {
  it("knows the editing tools of every CLI, and leaves the rest alone", () => {
    for (const name of ["Edit", "MultiEdit", "Write", "apply_patch", "str_replace_based_edit_tool", "NotebookEdit", "society_wiki_note"]) {
      expect(isDiffTool(name)).toBe(true);
    }
    for (const name of ["Bash", "Read", "Grep", "WebFetch", "Task"]) {
      expect(isDiffTool(name)).toBe(false);
    }
  });

  it("answers null for a call that edits nothing, rather than an empty diff", () => {
    expect(toolDiff("Bash", { command: "ls" })).toBeNull();
    // An edit whose arguments did not survive the transport: the row falls
    // back to its plain summary, which is honest. An empty diff would not be.
    expect(toolDiff("Edit", { file_path: "a.ts" })).toBeNull();
  });
});

describe("Claude Code's edits", () => {
  it("colours only the line that moved, keeping its neighbours grey", () => {
    const files = toolDiff("Edit", {
      file_path: "src/app.ts",
      old_string: "const a = 1;\nconst b = 2;\nconst c = 3;",
      new_string: "const a = 1;\nconst b = 22;\nconst c = 3;",
    });
    expect(files).not.toBeNull();
    expect(files![0].path).toBe("src/app.ts");
    expect(render(files![0].lines)).toBe(
      [" const a = 1;", "-const b = 2;", "+const b = 22;", " const c = 3;"].join("\n"),
    );
    expect(diffStat(files!)).toEqual({ added: 1, removed: 1 });
  });

  it("reads a MultiEdit as one file changed in several places, in order", () => {
    const files = toolDiff("MultiEdit", {
      file_path: "src/app.ts",
      edits: [
        { old_string: "one", new_string: "ONE" },
        { old_string: "two", new_string: "TWO" },
      ],
    });
    expect(files).toHaveLength(2);
    expect(files!.every((f) => f.path === "src/app.ts")).toBe(true);
    expect(diffStat(files!)).toEqual({ added: 2, removed: 2 });
  });

  it("treats a Write as a file being started: every line is an addition", () => {
    const files = toolDiff("Write", { file_path: "new.ts", content: "a\nb\n" });
    expect(files![0].created).toBe(true);
    expect(render(files![0].lines)).toBe("+a\n+b");
    expect(diffStat(files!)).toEqual({ added: 2, removed: 0 });
  });

  it("reads the text editor's own field names too", () => {
    const files = toolDiff("str_replace_based_edit_tool", {
      command: "str_replace",
      path: "x.py",
      old_str: "print(1)",
      new_str: "print(2)",
    });
    expect(files![0].path).toBe("x.py");
    expect(diffStat(files!)).toEqual({ added: 1, removed: 1 });
  });
});

describe("Codex's apply_patch", () => {
  const PATCH = [
    "*** Begin Patch",
    "*** Update File: src/main.py",
    "@@",
    " def main():",
    "-    print('old')",
    "+    print('new')",
    " ",
    "*** End Patch",
  ].join("\n");

  it("takes the file name out of the patch envelope", () => {
    const files = toolDiff("apply_patch", { input: PATCH });
    expect(files).toHaveLength(1);
    expect(files![0].path).toBe("src/main.py");
    expect(diffStat(files!)).toEqual({ added: 1, removed: 1 });
  });

  it("reads a plain unified header as well, and splits it per file", () => {
    const files = parsePatchText(
      [
        "--- a/one.ts",
        "+++ b/one.ts",
        "@@ -1,2 +1,2 @@",
        "-a",
        "+A",
        "--- a/two.ts",
        "+++ b/two.ts",
        "@@ -1,1 +1,1 @@",
        "-b",
        "+B",
      ].join("\n"),
    );
    expect(files.map((f) => f.path)).toEqual(["one.ts", "two.ts"]);
  });

  it("accepts the patch as a bare string argument", () => {
    expect(toolDiff("apply_patch", PATCH)![0].path).toBe("src/main.py");
  });
});

describe("long changes stay readable", () => {
  it("replaces untouched stretches with one gap rather than printing them", () => {
    const before = Array.from({ length: 40 }, (_, i) => `line ${i}`).join("\n");
    const after = before.replace("line 20", "line twenty");
    const files = toolDiff("Edit", { file_path: "big.txt", old_string: before, new_string: after });
    const shown = files![0].lines;
    // Three lines of context each side, the change itself, and a gap standing
    // in for everything else — not forty lines to find one.
    expect(shown.filter((l) => l.kind === "gap")).toHaveLength(2);
    expect(shown.length).toBeLessThan(12);
    expect(render(shown)).toContain("-line 20");
    expect(render(shown)).toContain("+line twenty");
  });

  it("does not try to match line-by-line past the size where it would stall", () => {
    const before = Array.from({ length: 1400 }, (_, i) => `a${i}`).join("\n");
    const after = Array.from({ length: 1400 }, (_, i) => `b${i}`).join("\n");
    const files = toolDiff("Edit", { file_path: "huge.txt", old_string: before, new_string: after });
    expect(files![0].added).toBe(1400);
    expect(files![0].removed).toBe(1400);
    // Painted up to the cap, and honest about the rest.
    expect(files![0].lines.length).toBeLessThanOrEqual(400);
    expect(files![0].truncated).toBeGreaterThan(0);
  });
});

describe("society memory writes", () => {
  it("paints a memory.md change red/green from the tool result", () => {
    const before = "---\ntype: society\n---\n\nold fact\n";
    const after = "---\ntype: society\n---\n\nold fact\n\nnew fact\n";
    const files = toolDiff(
      "society_wiki_note",
      { kind: "memory", text: "new fact" },
      JSON.stringify({ path: "society/scout/memory.md", before, after }),
    );
    expect(files).not.toBeNull();
    expect(files![0].path).toBe("society/scout/memory.md");
    expect(render(files![0].lines)).toContain("+new fact");
    expect(diffStat(files!).added).toBeGreaterThanOrEqual(1);
    expect(diffStat(files!).removed).toBe(0);
  });

  it("treats a new note as a file being started", () => {
    const after = "---\ntype: society\n---\n\n# Title\n\nbody\n";
    const files = toolDiff(
      "society_wiki_note",
      { kind: "note", title: "Title", text: "body" },
      JSON.stringify({ path: "society/scout/2026-01-01-title.md", before: "", after }),
    );
    expect(files![0].created).toBe(true);
  });
});

describe("every runner's editing tools", () => {
  // The shapes of real calls in thread logs (2026-12-07).
  it("paints Grok Build's search_replace and OpenCode's edit as diffs", () => {
    const grok = toolDiff("search_replace", { file_path: "run.bat", old_string: "budget=2500", new_string: "budget=8000" });
    expect(grok?.[0]).toMatchObject({ path: "run.bat", added: 1, removed: 1 });
    const opencode = toolDiff("edit", { filePath: "tests/test_x.py", oldString: "a == 1", newString: "a == 2" });
    expect(opencode?.[0]).toMatchObject({ path: "tests/test_x.py", added: 1, removed: 1 });
    const written = toolDiff("write", { filePath: "notes.md", content: "one\ntwo" });
    expect(written?.[0]).toMatchObject({ path: "notes.md", added: 2, created: true });
  });

  it("counts Antigravity's file tools as edits that carry no lines of their own", () => {
    for (const name of ["edit_file", "write_to_file", "replace_file_content", "multi_replace_file_content"]) {
      expect(isDiffTool(name)).toBe(true);
      expect(toolDiff(name, { TargetFile: "src/a.py" })).toBeNull();
    }
  });

  it("paints Antigravity edits and writes when before/after or content fields are present", () => {
    const edited = toolDiff("edit_file", { Path: "src/a.py", Target: "x = 1", Replacement: "x = 2" });
    expect(edited?.[0]).toMatchObject({ path: "src/a.py", added: 1, removed: 1 });
    const multi = toolDiff("edit_file", {
      Path: "src/a.py",
      Edits: [{ Target: "a", Replacement: "A" }, { Target: "b", Replacement: "B" }],
    });
    expect(multi).toHaveLength(2);
    const written = toolDiff("write_file", { Path: "src/new.py", Content: "line1\nline2\n" });
    expect(written?.[0]).toMatchObject({ path: "src/new.py", added: 2, created: true });
    const replaced = toolDiff("replace_file_content", {
      TargetFile: "src/b.py", TargetContent: "old", ReplacementContent: "new",
    });
    expect(replaced?.[0]).toMatchObject({ path: "src/b.py", added: 1, removed: 1 });
  });

  it("paints Kimi StrReplaceFile and ACP structured diff results", () => {
    const kimi = toolDiff("StrReplaceFile", { path: "src/k.py", edit: { old: "foo", new: "bar" } });
    expect(kimi?.[0]).toMatchObject({ path: "src/k.py", added: 1, removed: 1 });
    const acp = toolDiff(
      "fs_custom_edit",
      { path: "src/acp.py" },
      JSON.stringify({ diffs: [{ path: "src/acp.py", oldText: "a = 1", newText: "a = 2" }] }),
    );
    expect(acp?.[0]).toMatchObject({ path: "src/acp.py", added: 1, removed: 1 });
  });

  it("prefers complete tool-call Edits over a legacy 6,000-char truncated ACP output snapshot", () => {
    const truncated = "x".repeat(6_000);
    const files = toolDiff(
      "edit_file",
      {
        Path: "C:/wt/feat/src/chatFileDiff.test.ts",
        Edits: [
          { Target: "import { a } from './x';", Replacement: "import { a, b } from './x';" },
          { Target: "});", Replacement: "  it('adds', () => {\n    expect(1).toBe(1);\n  });\n});" },
        ],
      },
      JSON.stringify({
        diffs: [{ path: "/C:/wt/feat/src/chatFileDiff.test.ts", oldText: "x".repeat(5_728), newText: truncated }],
      }),
    );
    expect(files).not.toBeNull();
    expect(diffStat(files!)).toEqual({ added: 4, removed: 1 });
  });

  it("drops legacy 6,000-char truncated ACP snapshots when input carries no diff lines", () => {
    const res = toolDiff(
      "fs_custom_edit",
      { path: "src/large.ts" },
      JSON.stringify({ diffs: [{ path: "/C:/Repo/src/large.ts", oldText: "a".repeat(6_000), newText: "b".repeat(6_000) }] }),
    );
    expect(res).toBeNull();
  });

  it("parses unified patch ACP diff results with exact counts and normalized Windows paths", () => {
    const patch = [
      "--- a/C:/Repo/src/big.ts",
      "+++ b/C:/Repo/src/big.ts",
      "@@ -1,3 +1,4 @@",
      " line1",
      "-old",
      "+new1",
      "+new2",
      " line3",
    ].join("\n");
    const files = toolDiff(
      "fs_custom_edit",
      { path: "src/big.ts" },
      JSON.stringify({
        diffs: [{ path: "/C:/Repo/src/big.ts", patch, added: 21, removed: 1, truncated: 19 }],
      }),
    );
    expect(files).toHaveLength(1);
    expect(files![0]).toMatchObject({ path: "C:/Repo/src/big.ts", added: 21, removed: 1, truncated: 19 });
  });

  it("uses an untruncated ACP overwrite diff for write_file on an existing file, and keeps input Content for new files", () => {
    const overwrite = toolDiff(
      "write_file",
      { Path: "src/existing.ts", Content: "a\nB\nc\n", Overwrite: true },
      JSON.stringify({ diffs: [{ path: "src/existing.ts", oldText: "a\nb\nc\n", newText: "a\nB\nc\n" }] }),
    );
    expect(overwrite?.[0]).toMatchObject({ path: "src/existing.ts", added: 1, removed: 1, created: false });

    const created = toolDiff(
      "write_file",
      { Path: "src/new.ts", Content: "one\ntwo\nthree\n" },
      JSON.stringify({ diffs: [{ path: "src/new.ts", oldText: "", newText: "z".repeat(6_000) }] }),
    );
    expect(created?.[0]).toMatchObject({ path: "src/new.ts", added: 3, removed: 0, created: true });
  });

  it("leaves those runners' reading tools alone", () => {
    for (const name of ["read_file", "view_file", "grep_search", "run_command", "list_dir"]) expect(isDiffTool(name)).toBe(false);
  });
});
