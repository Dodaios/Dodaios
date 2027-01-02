import type { DiffFile, DiffLine as EditLine } from "@/components/agentchat/toolDiff";
import type { DiffHunk, DiffLine } from "@/components/agentic/sidePanel/explorer/explorerApi";

/** The marker a hunk shows when the file no longer holds the edited lines, so no line numbers are known. */
export const UNPLACED_HUNK_HEADER = "⋯";

/** Very large files stay as compact hunks so expanding them never stalls the panel. */
const MAX_FULL_FILE_DIFF_LINES = 10_000;
const HUNK_HEADER = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/;

function fileLines(text: string): string[] {
  const lines = text.split(/\r\n?|\n/);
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

type Anchors = Map<string, number[]>;

/** Locate each segment by its first surviving line, starting after the previous hit. */
function locate(lines: string[], needle: string[], from: number, anchors?: Anchors): number {
  const matchesAt = (start: number) => needle.every((text, i) => lines[start + i] === text);
  if (anchors) {
    const places = anchors.get(needle[0]) ?? [];
    for (const at of places) if (at >= from && matchesAt(at)) return at;
    for (const at of places) if (at < from && matchesAt(at)) return at;
    return -1;
  }
  for (let at = lines.indexOf(needle[0], from); at >= 0; at = lines.indexOf(needle[0], at + 1)) {
    if (matchesAt(at)) return at;
  }
  for (let at = lines.indexOf(needle[0]); at >= 0 && at < from; at = lines.indexOf(needle[0], at + 1)) {
    if (matchesAt(at)) return at;
  }
  return -1;
}

/** All tool edits on the same file share a single split and one pass over the disk text. */
export function fileEditHunks(edits: DiffFile[], text: string): DiffHunk[][] {
  const lines = fileLines(text);
  if (edits.length === 1) return [placeEdit(edits[0], lines)];
  const anchors: Anchors = new Map();
  // Index only candidate anchors, keeping memory proportional to the relevant lines.
  for (const edit of edits) {
    let first = true;
    for (const line of edit.lines) {
      if (line.kind === "gap") first = true;
      else if (first && line.kind !== "del") {
        anchors.set(line.text, []);
        first = false;
      }
    }
  }
  lines.forEach((value, index) => anchors.get(value)?.push(index));
  return edits.map((edit) => placeEdit(edit, lines, anchors));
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
  return placeEdit(file, text === null ? null : fileLines(text));
}

function placeEdit(file: DiffFile, lines: string[] | null, anchors?: Anchors): DiffHunk[] {
  const segments: EditLine[][] = [[]];
  for (const line of file.lines) {
    if (line.kind === "gap") segments.push([]);
    else segments[segments.length - 1].push(line);
  }
  let from = 0;
  // How far the old numbering runs ahead of the new one, from the hunks above.
  let shift = 0;
  const hunks: DiffHunk[] = [];
  for (const segment of segments) {
    if (!segment.length) continue;
    const after = segment.filter((line) => line.kind !== "del").map((line) => line.text);
    const before = segment.length - segment.filter((line) => line.kind === "add").length;
    const at = lines && after.length ? locate(lines, after, from, anchors) : -1;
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

export interface DeletedBlock {
  /** 1-based line number in the current file after which removed lines appear (0 = top of file). */
  afterLineNumber: number;
  lines: string[];
}

export interface EditorDiffOverlay {
  /** 1-based line numbers added in the current file. */
  addedLines: number[];
  /** Removed line blocks anchored after a line in the current file. */
  deletedBlocks: DeletedBlock[];
  /** First changed 1-based line number to scroll into view, if any. */
  firstChangedLine: number | null;
}

/**
 * Extract Monaco-ready added line numbers and anchored deleted-line blocks from
 * diff hunks so the editable FileEditor can show red/green changes inline.
 */
export function extractEditorDiff(hunks: readonly DiffHunk[]): EditorDiffOverlay {
  const addedSet = new Set<number>();
  const deletedBlocks: DeletedBlock[] = [];

  for (const hunk of hunks) {
    const headerMatch = HUNK_HEADER.exec(hunk.header);
    const headerAnchor = headerMatch
      ? Math.max(0, (headerMatch[4] === "0" ? Number(headerMatch[3]) : Number(headerMatch[3]) - 1))
      : null;

    const lines = hunk.lines;
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (line.kind === "add") {
        if (line.new_no !== null && line.new_no > 0) addedSet.add(line.new_no);
        i += 1;
        continue;
      }
      if (line.kind === "del") {
        const start = i;
        const removed: string[] = [];
        while (i < lines.length && lines[i].kind === "del") {
          removed.push(lines[i].text);
          i += 1;
        }
        let anchor: number | null = null;
        for (let prev = start - 1; prev >= 0; prev--) {
          if (lines[prev].new_no !== null) {
            anchor = lines[prev].new_no!;
            break;
          }
        }
        if (anchor === null) {
          for (let next = i; next < lines.length; next++) {
            if (lines[next].new_no !== null) {
              anchor = Math.max(0, lines[next].new_no! - 1);
              break;
            }
          }
        }
        if (anchor === null) anchor = headerAnchor;
        if (anchor !== null && removed.length > 0) {
          deletedBlocks.push({ afterLineNumber: Math.max(0, anchor), lines: removed });
        }
        continue;
      }
      i += 1;
    }
  }

  const addedLines = [...addedSet].sort((a, b) => a - b);
  let firstChangedLine: number | null = addedLines.length ? addedLines[0] : null;
  for (const block of deletedBlocks) {
    const candidate = Math.max(1, block.afterLineNumber);
    if (firstChangedLine === null || candidate < firstChangedLine) {
      firstChangedLine = candidate;
    }
  }
  return { addedLines, deletedBlocks, firstChangedLine };
}
