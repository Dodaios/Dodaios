import type { DeskEdit } from "../contract";

export type WindowFrame = {
  source: string;
  before?: string;
  line: number;
  column: number;
  numbers: number[];
  beforeNumbers: number[];
  begin: number;
  end: number;
  caret: boolean;
  rolling: boolean;
};

function anchored(value: number) {
  return Number.isInteger(value) && value > 0 && value <= 9_999_999 ? value : 0;
}

// The native desk clock supplies 28 steps per confirmed edit. Keep a
// snapshot's context still, including blank lines carrying physical offsets.
export function project(edit: DeskEdit): WindowFrame {
  const rows: string[] = [];
  const old: string[] = [];
  const numbers: number[] = [];
  const beforeNumbers: number[] = [];
  const positions =
    Array.isArray(edit.positions) && edit.positions.length === edit.lines.length
      ? edit.positions
      : null;
  // Context, entire hunks or sensitive rows may have been omitted. Only
  // a disk window preserves physical rows, including empty lines.
  const offset = edit.snapshot && !edit.diff ? anchored(edit.offset) : 0;
  edit.lines.forEach((value, i) => {
    if (!edit.diff) {
      rows.push(value);
      numbers.push(offset ? anchored(offset + i) : 0);
    } else if (value.startsWith("-")) {
      old.push(value.slice(1));
      beforeNumbers.push(positions ? anchored(positions[i]) : 0);
    } else if (value.startsWith("+")) {
      rows.push(value.slice(1));
      numbers.push(positions ? anchored(positions[i]) : 0);
    }
  });
  const partial = edit.snapshot && !edit.diff;
  const begin = partial ? Math.max(0, Math.min(edit.start, rows.length)) : 0;
  const end = partial ? Math.max(begin, Math.min(edit.end, rows.length)) : rows.length;
  const known = end > begin;
  const rolling = known && edit.step >= 0 && edit.step < 28;
  let active = known ? end - 1 : 0;
  if (rolling) {
    const total = rows.slice(begin, end).reduce((sum, text) => sum + text.length + 1, 0);
    let remaining = Math.max(1, Math.floor((total * (edit.step + 1)) / 29));
    for (let i = begin; i < end; i++) {
      const row = rows[i];
      if (remaining > 0) active = i;
      let take = Math.min(row.length, Math.max(0, remaining));
      if (take > 0 && take < row.length && /[\uD800-\uDBFF]/.test(row[take - 1])) take--;
      rows[i] = row.slice(0, take);
      remaining -= row.length + 1;
    }
  }
  return {
    source: rows.join("\n"),
    before: edit.diff ? old.join("\n") : undefined,
    line: active + 1,
    column: (rows[active]?.length ?? 0) + 1,
    begin,
    end,
    numbers,
    beforeNumbers,
    caret: known,
    rolling,
  };
}
