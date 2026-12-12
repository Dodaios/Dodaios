import type { DiffFile, DiffLine as EditLine } from "@/components/agentchat/toolDiff";
import type { DiffHunk, DiffLine } from "@/components/agentic/sidePanel/explorer/explorerApi";

/** The marker a hunk shows when the file no longer holds the edited lines, so no line numbers are known. */
export const UNPLACED_HUNK_HEADER = "⋯";

/** Very large files stay as compact hunks so expanding them never stalls the panel. */
const MAX_FULL_FILE_DIFF_LINES = 10_000;
const HUNK_HEADER = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/;

function fileLines(text: string): string[] {
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  // A file ending in a newline has no empty last line.
  if (lines.length > 1 && lines[lines.length - 1] === "") lines.pop();
  return lines;
}

/**
 * Expand placed diff hunks into one continuous full-file view using the
 * current text on disk, so the reader can scroll through the whole file while
 * seeing removed and added lines in place. Falls back to `hunks` unchanged
 * when any hunk is unplaced, overlaps, or exceeds the file length.
 */
export function expandFullFileHunks(hunks: DiffHunk[], text: string): DiffHunk[] {
  if (!hunks.length) return hunks;
  const lines = fileLines(text);
  if (!lines.length || lines.length > MAX_FULL_FILE_DIFF_LINES) return hunks;

  const parsed: Array<{ hunk: DiffHunk; oldStart: number; insertBefore: number; endNew: number }> = [];
  for (const hunk of hunks) {
    const match = HUNK_HEADER.exec(hunk.header);
    if (!match) return hunks;
    const oldStart = Number(match[1]);
    const newStart = Number(match[3]);
    const newCount = match[4] === undefined ? 1 : Number(match[4]);
    const insertBefore = newCount === 0 ? newStart + 1 : newStart;
    const endNew = newCount === 0 ? newStart : newStart + newCount - 1;
    if (insertBefore < 1 || endNew > lines.length) return hunks;
    parsed.push({ hunk, oldStart, insertBefore, endNew });
  }
  parsed.sort((a, b) => a.insertBefore - b.insertBefore || a.oldStart - b.oldStart);

  const merged: DiffLine[] = [];
  let cursorNew = 1;
  let cursorOld = 1;
  for (const { hunk, insertBefore } of parsed) {
    if (insertBefore < cursorNew) return hunks;
    while (cursorNew < insertBefore) {
      merged.push({
        kind: "ctx",
        text: lines[cursorNew - 1],
        old_no: cursorOld++,
        new_no: cursorNew++,
      });
    }
    for (const line of hunk.lines) {
      merged.push(line);
      if (line.kind !== "add") cursorOld = (line.old_no ?? cursorOld) + 1;
      if (line.kind !== "del") cursorNew = (line.new_no ?? cursorNew) + 1;
    }
  }
  while (cursorNew <= lines.length) {
    merged.push({
      kind: "ctx",
      text: lines[cursorNew - 1],
      old_no: cursorOld++,
      new_no: cursorNew++,
    });
  }
  return [{ header: "", lines: merged }];
}

/** Where `needle` starts in `lines`, looking from `from` first and then from the top; -1 when absent. */
function locate(lines: string[], needle: string[], from: number): number {
  const matchesAt = (start: number) => needle.every((text, i) => lines[start + i] === text);
  for (let start = from; start + needle.length <= lines.length; start++) if (matchesAt(start)) return start;
  for (let start = 0; start < Math.min(from, lines.length - needle.length + 1); start++) if (matchesAt(start)) return start;
  return -1;
}

/**
 * One edit, drawn the way the Changes view draws a file: hunks with both line
 * numbers in the gutter.
 *
 * An edit names only the lines it touched, not where they sit. Its "after"
 * side (unchanged plus added lines) is looked up in the file as it is now; where
 * it is found, the lines get their numbers. Where the file has moved on since
 * the edit, the hunk is drawn without numbers.
 */
export function editHunks(file: DiffFile, text: string | null): DiffHunk[] {
  const segments: EditLine[][] = [[]];
  for (const line of file.lines) {
    if (line.kind === "gap") segments.push([]);
    else segments[segments.length - 1].push(line);
  }
  const lines = text === null ? null : fileLines(text);
  let from = 0;
  // How far the old numbering runs ahead of the new one, from the hunks above.
  let shift = 0;
  const hunks: DiffHunk[] = [];
  for (const segment of segments) {
    if (!segment.length) continue;
    const after = segment.filter((line) => line.kind !== "del").map((line) => line.text);
    const before = segment.length - segment.filter((line) => line.kind === "add").length;
    const at = lines && after.length ? locate(lines, after, from) : -1;
    let oldNo = at < 0 ? null : at + 1 + shift;
    let newNo = at < 0 ? null : at + 1;
    const out: DiffLine[] = segment.map((line) => {
      const kind = line.kind as DiffLine["kind"];
      const row: DiffLine = {
        kind,
        text: line.text,
        old_no: kind === "add" || oldNo === null ? null : oldNo++,
        new_no: kind === "del" || newNo === null ? null : newNo++,
      };
      return row;
    });
    hunks.push({
      header: at < 0 ? UNPLACED_HUNK_HEADER : `@@ -${at + 1 + shift},${before} +${at + 1},${after.length} @@`,
      lines: out,
    });
    if (at >= 0) from = at + after.length;
    shift += before - after.length;
  }
  return hunks;
}
