/** Plays the operator's own keystrokes. The game compiles the timeline once and
 * moves the robot's hands from the same numbers, so nothing here invents a
 * tempo, a character or a pause. */
import { useEffect, useReducer, useRef } from "react";
import type { LiveDesk, LiveEdit, Move, Timed } from "./contract";

let base = 0;
let rate = 0;
let since = 0;

/** Studio time and speed. The game repeats both several times per second. */
export function setClock(seconds: number, speed: number) {
  if (!Number.isFinite(seconds) || !Number.isFinite(speed) || speed < 0) return;
  base = seconds;
  rate = Math.min(speed, 4);
  since = performance.now();
}

export const studioTime = () => base + ((performance.now() - since) / 1000) * rate;
export const elapsed = (start: number, now = studioTime()) => (now - start) * 1000;

/** Re-render only when the visible result changes, and stop after the last key. */
export function usePlayback<T>(read: () => T, id: (value: T) => string, until: number): T {
  const [, refresh] = useReducer((n: number) => n + 1, 0);
  const value = read();
  const latest = useRef({ read, id, seen: "" });
  latest.current = { read, id, seen: id(value) };
  // Each projection may bring a new step, so every render starts the watch.
  useEffect(() => {
    let frame = 0;
    const tick = () => {
      const current = latest.current;
      if (current.id(current.read()) !== current.seen) refresh();
      if (studioTime() < until) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  });
  return value;
}

/** Units of inserted text on the screen, or -1 before the first key. */
export function typedCount(keys: Timed["keys"], ms: number, hunk = 0): number {
  let count = -1;
  for (const [at, block, units] of keys) {
    if (at > ms) break;
    if (block === hunk) count = units;
  }
  return count;
}

function suggestion(ghosts: Timed["ghosts"], ms: number, hunk: number): number {
  for (const [from, until, block, end] of ghosts)
    if (block === hunk && ms >= from && ms < until) return end;
  return 0;
}

export const lineAt = (text: string, step: Timed, ms: number) => {
  const count = Math.max(0, typedCount(step.keys, ms));
  const end = suggestion(step.ghosts, ms, 0);
  return { shown: text.slice(0, count), ghost: end > count ? text.slice(count, end) : "" };
};

const smooth = (t: number) => {
  const x = Math.max(0, Math.min(1, t));
  return x * x * (3 - 2 * x);
};
export const travel = ([from, to]: Move, ms: number) => smooth((ms - from) / Math.max(1, to - from));

export type Page = {
  source: string;
  /** One number per row. Zero means that the row has no known position. */
  numbers: number[];
  /** UTF-16 offsets into the source. */
  caret: number;
  selection: [number, number] | null;
  ghost: string;
  /** Rows typed so far, for the change marks in the gutter. */
  touched: [number, number][];
  playing: boolean;
  dirty: boolean;
};

/** The document exactly as far as the hands have typed it. */
export function pageAt(edit: LiveEdit, moves: Move[], ms: number): Page {
  const rows: string[] = [];
  const numbers: number[] = [];
  const touched: [number, number][] = [];
  let offset = 0;
  let caret = -1;
  let first = -1;
  let selection: Page["selection"] = null;
  let ghost = "";
  let started = false;
  edit.hunks.forEach((hunk, index) => {
    const count = typedCount(edit.keys, ms, index);
    const changes = hunk.remove > 0 || hunk.text.length > 0;
    const end = hunk.at + hunk.remove;
    if (count >= 0) started = true;
    if (count >= 0 && hunk.drop) {
      caret = Math.max(0, offset - 1);
      return;
    }
    const typed = count < 0 ? 0 : count;
    const text =
      count < 0
        ? hunk.old
        : hunk.old.slice(0, hunk.at) + hunk.text.slice(0, typed) + hunk.old.slice(end);
    const begin = rows.length;
    const lines = text.split("\n");
    lines.forEach((line, row) => {
      const previous = numbers[numbers.length - 1] || 0;
      numbers.push(hunk.line > 0 ? hunk.line + row : hunk.line < 0 && previous ? previous + 1 : 0);
      rows.push(line);
    });
    if (changes) {
      if (first < 0) first = offset + hunk.at;
      if (count >= 0) {
        caret = offset + hunk.at + typed;
        const above = text.slice(0, hunk.at).split("\n").length - 1;
        const height = hunk.text.slice(0, typed).split("\n").length;
        touched.push([begin + above + 1, begin + above + height]);
        const until = suggestion(edit.ghosts, ms, index);
        if (until > typed) ghost = hunk.text.slice(typed, until);
      } else {
        for (const move of moves) {
          const [from, , spot, block, , button] = move;
          if (spot !== 0 || block !== index || ms < from) continue;
          if (button === 3) {
            const reach = offset + hunk.at + Math.round(hunk.remove * travel(move, ms));
            selection = [offset + hunk.at, reach];
            caret = reach;
          } else if (ms >= move[1]) caret = offset + hunk.at;
        }
      }
    }
    offset += text.length + 1;
  });
  const playing = ms >= 0 && ms < edit.end;
  return {
    source: rows.join("\n"),
    numbers,
    caret: caret < 0 ? Math.max(0, first) : caret,
    selection,
    ghost,
    touched,
    playing,
    dirty: started && ms < edit.commit,
  };
}

export const pageId = (page: Page) =>
  [page.source, page.caret, page.selection, page.ghost, page.playing, page.dirty].join("\u0000");

export type ShellRow = { text: string; state: string; exit?: number; ghost?: string; typing?: boolean };

/** Finished commands and the one under the hands. A result needs Enter first. */
export function shellAt(live: LiveDesk, now: number): ShellRow[] {
  const rows: ShellRow[] = live.shell.map((row) => ({ ...row }));
  const step = live.step;
  if (step?.kind === "command") {
    const ms = elapsed(step.start, now);
    const { shown, ghost } = lineAt(step.text, step, ms);
    if (ms >= step.commit) rows.push({ text: step.text, state: step.state, exit: step.exit });
    else rows.push({ text: shown, ghost, state: "", typing: true });
  }
  return rows.slice(-6);
}

export const shellId = (rows: ShellRow[]) => JSON.stringify(rows);
export const liveUntil = (live: LiveDesk) =>
  Math.max(
    live.step ? live.step.start + live.step.end / 1000 : 0,
    live.edit ? live.edit.start + live.edit.end / 1000 : 0,
  ) + 0.2;

/** The page in front: a step brings its file up when it is carried out. */
export const pageOf = (live: LiveDesk, now = studioTime()): LiveEdit | undefined =>
  live.step?.view && elapsed(live.step.start, now) >= live.step.commit ? live.step.view : live.edit;
