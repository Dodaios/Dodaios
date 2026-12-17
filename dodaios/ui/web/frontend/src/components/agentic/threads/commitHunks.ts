import { editScript, MAX_DIFF_LINES } from "../editor/lineDiff";
import type { DiffHunk, DiffLine } from "../sidePanel/explorer/explorerApi";

// Include the terminator in equality so a missing final newline is a change.
const lines = (text: string) => text.match(/[^\n]*\n|[^\n]+$/g) ?? [];

export function commitHunks(before: string, after: string) {
  if (before === after) return { hunks: [], added: 0, removed: 0 };
  const a = lines(before), b = lines(after);
  if (a.length + b.length > MAX_DIFF_LINES) return null;
  const steps = !a.length ? b.map(() => "+" as const) : !b.length ? a.map(() => "-" as const) : editScript(a, b);
  if (!steps || steps.length > 3000 && (!a.length || !b.length)) return null;
  const hunks: DiffHunk[] = [];
  let old = 0, next = 0, added = 0, removed = 0;
  let end = 0;
  for (let i = 0; i < steps.length; i++) {
    if (steps[i] === "=") continue;
    const start = Math.max(end, i - 3);
    old += start - end;
    next += start - end;
    const oldStart = old, newStart = next;
    const rows: DiffLine[] = [];
    let last = i;
    for (let j = i + 1; j < steps.length && j <= last + 7; j++) {
      if (steps[j] !== "=") last = j;
    }
    end = Math.min(steps.length, last + 4);
    for (let j = start; j < end; j++) {
      const step = steps[j];
      const raw = step === "+" ? b[next] : a[old];
      if (step === "+") added++;
      if (step === "-") removed++;
      rows.push({
        kind: step === "+" ? "add" : step === "-" ? "del" : "ctx",
        text: raw.replace(/\r?\n$/, "") + (raw.endsWith("\n") ? "" : " ⏎̸"),
        old_no: step === "+" ? null : ++old,
        new_no: step === "-" ? null : ++next,
      });
    }
    const range = (from: number, to: number) => [from === to ? from : from + 1, to - from].join(",");
    hunks.push({ header: "@@ -" + range(oldStart, old) + " +" + range(newStart, next) + " @@", lines: rows });
    i = end - 1;
  }
  return { hunks, added, removed };
}
