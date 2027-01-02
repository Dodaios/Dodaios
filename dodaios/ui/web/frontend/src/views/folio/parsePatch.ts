/**
 * A unified diff as text → files, hunks and numbered lines, ready to paint.
 *
 * The review of a project that is not on GitHub gets its changes as one patch
 * (`GET /api/folio/runs/{id}/diff`). Pure and tolerant: a line it cannot place
 * is skipped, a patch cut off in the middle still shows what arrived.
 */

export interface PatchLine {
  kind: "add" | "del" | "ctx";
  text: string;
  oldNo: number | null;
  newNo: number | null;
}

export interface PatchHunk {
  /** The `@@ -1,4 +1,6 @@ …` line as it came. */
  header: string;
  lines: PatchLine[];
}

export interface PatchFile {
  path: string;
  hunks: PatchHunk[];
  /** A file git would not print line by line. */
  binary: boolean;
}

const HUNK = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/;

function cleanPath(raw: string): string {
  const path = raw.trim().replace(/\t.*$/, "");
  if (path === "/dev/null") return "";
  return path.replace(/^"?(?:a|b)\//, "").replace(/"$/, "");
}

export function parsePatch(patch: string): PatchFile[] {
  const files: PatchFile[] = [];
  let file: PatchFile | null = null;
  let hunk: PatchHunk | null = null;
  let oldNo = 0;
  let newNo = 0;

  const open = (path: string): PatchFile => {
    const next: PatchFile = { path, hunks: [], binary: false };
    files.push(next);
    hunk = null;
    return next;
  };

  for (const line of patch.replace(/\r\n/g, "\n").split("\n")) {
    if (line.startsWith("diff --git ")) {
      // `diff --git a/src/x.ts b/src/x.ts`: the second path is the file's name now.
      const names = / b\/(.+)$/.exec(line);
      file = open(names ? names[1] : "");
      continue;
    }
    if (line.startsWith("--- ") && !hunk) {
      if (!file) file = open("");
      if (!file.path) file.path = cleanPath(line.slice(4));
      continue;
    }
    if (line.startsWith("+++ ") && !hunk) {
      if (!file) file = open("");
      // A deleted file has `/dev/null` here; then the old name stays.
      file.path = cleanPath(line.slice(4)) || file.path;
      continue;
    }
    if (line.startsWith("Binary files ") || line === "GIT binary patch") {
      if (file) file.binary = true;
      continue;
    }
    const start = HUNK.exec(line);
    if (start) {
      if (!file) file = open("");
      oldNo = Number(start[1]);
      newNo = Number(start[2]);
      hunk = { header: line, lines: [] };
      file.hunks.push(hunk);
      continue;
    }
    if (!hunk) continue;
    const mark = line[0];
    if (mark === "+") {
      hunk.lines.push({ kind: "add", text: line.slice(1), oldNo: null, newNo });
      newNo += 1;
    } else if (mark === "-") {
      hunk.lines.push({ kind: "del", text: line.slice(1), oldNo, newNo: null });
      oldNo += 1;
    } else if (mark === " ") {
      hunk.lines.push({ kind: "ctx", text: line.slice(1), oldNo, newNo });
      oldNo += 1;
      newNo += 1;
    }
    // `\ No newline at end of file` and anything else is not a line of the file.
  }
  return files;
}

export interface SplitDiffRow {
  left: PatchLine | null;
  right: PatchLine | null;
}

/** Pair consecutive deletions and additions into side-by-side rows for split diff view. */
export function splitHunkLines(lines: PatchLine[]): SplitDiffRow[] {
  const rows: SplitDiffRow[] = [];
  let i = 0;
  while (i < lines.length) {
    const cur = lines[i];
    if (cur.kind === "ctx") {
      rows.push({ left: cur, right: cur });
      i += 1;
      continue;
    }
    if (cur.kind === "del") {
      const dels: PatchLine[] = [];
      while (i < lines.length && lines[i].kind === "del") {
        dels.push(lines[i]);
        i += 1;
      }
      const adds: PatchLine[] = [];
      while (i < lines.length && lines[i].kind === "add") {
        adds.push(lines[i]);
        i += 1;
      }
      const count = Math.max(dels.length, adds.length);
      for (let k = 0; k < count; k += 1) {
        rows.push({ left: dels[k] ?? null, right: adds[k] ?? null });
      }
      continue;
    }
    rows.push({ left: null, right: cur });
    i += 1;
  }
  return rows;
}
