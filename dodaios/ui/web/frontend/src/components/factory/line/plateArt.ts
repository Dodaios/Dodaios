import type { DiffLine } from "@/components/agentchat/toolDiff";

import { clock, verdictOf, type FactoryOrder, type OrderCheck, type RevisionDiff } from "../data/orders";

/**
 * Everything the Factory writes onto a surface: the plate a sled carries, a
 * machine's console, the bench's wall display, a stop's sign.
 *
 * These pictures are the bridge between the staging and the truth. A plate
 * shows the order's own words, the real file name and the real changed lines;
 * a console says what its machine has evidence for and when it was recorded.
 */

/** Looks a text up in the Factory's strings and fills its `{names}`. */
export type Say = (key: string, vars?: Record<string, string | number>) => string;

const MONO = '"JetBrains Mono", ui-monospace, Menlo, monospace';
const SANS = '"Inter Variable", "Inter", system-ui, sans-serif';

const INK = "#f1dcb4";
const INK_DIM = "#a48c66";
const ADD = "#9fe39a";
const DEL = "#f29a86";
const AMBER = "#ffbf3d";
const BAD = "#ff6a52";
const GOOD = "#74e39b";

function clip(context: CanvasRenderingContext2D, text: string, width: number): string {
  if (context.measureText(text).width <= width) return text;
  let cut = text;
  while (cut.length > 1 && context.measureText(`${cut}…`).width > width) cut = cut.slice(0, -1);
  return `${cut}…`;
}

/** Break a text into at most `lines` lines of the given width. */
function wrap(context: CanvasRenderingContext2D, text: string, width: number, lines: number): string[] {
  const words = text.replace(/\s+/g, " ").trim().split(" ");
  const out: string[] = [];
  let line = "";
  for (const word of words) {
    const next = line ? `${line} ${word}` : word;
    if (context.measureText(next).width <= width) {
      line = next;
      continue;
    }
    if (line) out.push(line);
    line = word;
    if (out.length === lines) break;
  }
  if (out.length < lines && line) out.push(line);
  if (out.length === lines && words.join(" ").length > out.join(" ").length) out[lines - 1] = clip(context, `${out[lines - 1]}…`, width);
  return out.map((entry) => clip(context, entry, width));
}

function hueColour(hue: number, light = 62, chroma = 85): string {
  return `hsl(${Math.round(hue * 360)} ${chroma}% ${light}%)`;
}

export interface PlateFace {
  order: FactoryOrder;
  hue: number;
  /** The output stamped on the plate, or null for a slab that only carries the order. */
  diff: RevisionDiff | null;
  /** How many changes the order had when this one was stamped. */
  revision: number;
  /** A produced picture to show in place of changed lines. */
  picture: CanvasImageSource | null;
  pictureName: string;
  /** A produced 3D model stands on the plate: the plate names its file. */
  model: { name: string; note: string } | null;
  /** The recorded check whose mark the plate carries. */
  check: OrderCheck | null;
}

/** The slab's metal: dark, with a faint grain, so bright text reads as struck into it. */
function plateGround(context: CanvasRenderingContext2D, width: number, height: number, hue: number): void {
  const ground = context.createLinearGradient(0, 0, 0, height);
  ground.addColorStop(0, "#2a1d12");
  ground.addColorStop(1, "#16100b");
  context.fillStyle = ground;
  context.fillRect(0, 0, width, height);
  context.globalAlpha = 0.07;
  context.fillStyle = "#ffd9a0";
  for (let line = 0; line < height; line += 5) context.fillRect(0, line, width, 1);
  context.globalAlpha = 1;
  context.strokeStyle = "#5a3f22";
  context.lineWidth = 10;
  context.strokeRect(5, 5, width - 10, height - 10);
  context.fillStyle = hueColour(hue);
  context.fillRect(10, 10, width - 20, 16);
}

function diffRow(context: CanvasRenderingContext2D, line: DiffLine, x: number, y: number, width: number, rowHeight: number): void {
  if (line.kind === "gap") {
    context.fillStyle = INK_DIM;
    context.fillText("⋯", x + 34, y);
    return;
  }
  if (line.kind !== "ctx") {
    context.fillStyle = line.kind === "add" ? "rgba(120,220,120,0.14)" : "rgba(240,110,90,0.14)";
    context.fillRect(x, y - rowHeight * 0.74, width, rowHeight);
    context.fillStyle = line.kind === "add" ? ADD : DEL;
    context.fillRect(x, y - rowHeight * 0.74, 7, rowHeight);
  }
  context.fillStyle = line.kind === "add" ? ADD : line.kind === "del" ? DEL : INK_DIM;
  context.fillText(line.kind === "add" ? "+" : line.kind === "del" ? "−" : " ", x + 16, y);
  context.fillText(clip(context, line.text.replace(/\t/g, "  "), width - 52), x + 46, y);
}

/** The lines worth showing first: the changed ones, each with a little of what is around it. */
export function plateLines(lines: readonly DiffLine[], limit: number): { shown: DiffLine[]; more: number } {
  const changed = lines.filter((line) => line.kind === "add" || line.kind === "del").length;
  if (lines.length <= limit) return { shown: [...lines], more: 0 };
  const first = Math.max(0, lines.findIndex((line) => line.kind === "add" || line.kind === "del") - 1);
  const shown = lines.slice(first, first + limit);
  const shownChanged = shown.filter((line) => line.kind === "add" || line.kind === "del").length;
  return { shown, more: Math.max(0, changed - shownChanged) };
}

export function paintPlate(canvas: HTMLCanvasElement, face: PlateFace, say: Say): void {
  const context = canvas.getContext("2d");
  if (!context) return;
  const { width, height } = canvas;
  const { order, diff, hue } = face;
  plateGround(context, width, height, hue);
  context.textBaseline = "alphabetic";

  // Head: the thread's code in the order's colour, whose order it is, which change.
  context.font = `700 34px ${MONO}`;
  context.fillStyle = hueColour(hue, 70);
  context.fillText(`#${order.code}`, 34, 74);
  const codeWidth = context.measureText(`#${order.code}`).width;
  context.font = `600 30px ${SANS}`;
  context.fillStyle = INK;
  const stage = face.model ? say("plate.model") : diff || face.picture ? say("plate.revision", { n: face.revision, files: order.files }) : say("plate.ordered");
  const stageWidth = context.measureText(stage).width;
  context.fillText(stage, width - 34 - stageWidth, 74);
  context.fillStyle = INK_DIM;
  context.fillText(clip(context, `${order.agent_label} · ${order.title}`, width - 110 - codeWidth - stageWidth), 52 + codeWidth, 74);
  context.fillStyle = "#5a3f22";
  context.fillRect(30, 90, width - 60, 3);

  if (face.model) {
    // A pallet for a model: its file's name along the front edge, clear of where the model stands.
    context.font = `800 54px ${MONO}`;
    context.fillStyle = INK;
    context.fillText(clip(context, face.model.name, width - 80), 40, height - 96);
    context.font = `500 26px ${SANS}`;
    context.fillStyle = INK_DIM;
    context.fillText(clip(context, face.model.note, width - 80), 40, height - 52);
  } else if (face.picture) {
    // A produced picture: the pixels themselves, framed.
    const box = { x: 40, y: 150, w: width - 80, h: height - 230 };
    const source = face.picture as { width: number; height: number };
    const scale = Math.min(box.w / source.width, box.h / source.height);
    const w = source.width * scale;
    const h = source.height * scale;
    context.font = `700 34px ${MONO}`;
    context.fillStyle = INK;
    context.fillText(clip(context, face.pictureName, width - 80), 34, 134);
    context.drawImage(face.picture, box.x + (box.w - w) / 2, box.y + (box.h - h) / 2, w, h);
    context.strokeStyle = "#7a5a30";
    context.lineWidth = 3;
    context.strokeRect(box.x + (box.w - w) / 2, box.y + (box.h - h) / 2, w, h);
  } else if (diff) {
    context.font = `800 62px ${MONO}`;
    context.fillStyle = INK;
    context.fillText(clip(context, diff.name || say("plate.no_file"), width - 70), 34, 160);
    context.font = `500 26px ${MONO}`;
    context.fillStyle = INK_DIM;
    const tally = `+${diff.added} −${diff.removed}`;
    const tallyWidth = context.measureText(tally).width;
    context.fillText(clip(context, diff.folder, width - 100 - tallyWidth), 36, 200);
    context.fillStyle = ADD;
    context.fillText(`+${diff.added}`, width - 34 - tallyWidth, 200);
    context.fillStyle = DEL;
    context.fillText(` −${diff.removed}`, width - 34 - context.measureText(` −${diff.removed}`).width, 200);
    const rowHeight = 40;
    const top = 256;
    const rows = Math.floor((height - top - 70) / rowHeight);
    const { shown, more } = plateLines(diff.lines, rows);
    context.font = `500 30px ${MONO}`;
    shown.forEach((line, index) => diffRow(context, line, 30, top + index * rowHeight, width - 60, rowHeight));
    if (shown.length === 0) {
      context.fillStyle = INK_DIM;
      context.fillText(say("plate.no_lines"), 36, top);
    }
    if (more > 0) {
      context.fillStyle = INK_DIM;
      context.font = `500 21px ${SANS}`;
      context.fillText(say("plate.more_lines", { n: more }), 36, height - 32);
    }
  } else {
    // A fresh slab: the order's own words, nothing else yet.
    context.font = `600 40px ${SANS}`;
    context.fillStyle = INK;
    wrap(context, order.order?.text || order.title, width - 80, 6).forEach((line, index) => context.fillText(line, 40, 170 + index * 54));
    context.font = `500 24px ${SANS}`;
    context.fillStyle = INK_DIM;
    context.fillText(say("plate.awaiting_output"), 40, height - 40);
  }

  if (face.check) stamp(context, width, height, face.check, say);
}

/** A check's mark: struck at an angle into the plate's corner, pass or fail. */
function stamp(context: CanvasRenderingContext2D, width: number, height: number, check: OrderCheck, say: Say): void {
  const verdict = verdictOf(check);
  const colour = verdict === "passed" ? GOOD : verdict === "failed" ? BAD : INK_DIM;
  context.save();
  context.translate(width - 250, height - 120);
  context.rotate(-0.12);
  context.fillStyle = "rgba(12,8,5,0.82)";
  context.fillRect(-210, -62, 420, 124);
  context.strokeStyle = colour;
  context.lineWidth = 6;
  context.strokeRect(-210, -62, 420, 124);
  context.strokeRect(-200, -52, 400, 104);
  context.fillStyle = colour;
  context.textAlign = "center";
  context.font = `800 38px ${SANS}`;
  context.fillText(say(`plate.check_${verdict}`), 0, -8);
  context.font = `500 19px ${MONO}`;
  context.fillText(clip(context, check.summary || check.command, 380), 0, 20);
  context.font = `500 17px ${MONO}`;
  context.fillText(clip(context, `${check.command.slice(0, 28)} · ${clock(check.at_ms)}`, 380), 0, 44);
  context.restore();
  context.textAlign = "left";
}

export type ConsoleTone = "idle" | "work" | "ask" | "bad" | "good";

export interface ConsoleFace {
  title: string;
  /** The machine's verdict in a few words, and what it rests on. */
  headline: string;
  lines: string[];
  tone: ConsoleTone;
  hue: number | null;
  /** The piece in front of the machine, or "" when there is none. */
  code: string;
}

const TONE_COLOUR: Record<ConsoleTone, string> = { idle: INK_DIM, work: "#ffd59a", ask: AMBER, bad: BAD, good: GOOD };

export function paintConsole(canvas: HTMLCanvasElement, face: ConsoleFace): void {
  const context = canvas.getContext("2d");
  if (!context) return;
  const { width, height } = canvas;
  context.fillStyle = "#0d0906";
  context.fillRect(0, 0, width, height);
  context.fillStyle = face.hue === null ? "#3b2a18" : hueColour(face.hue);
  context.fillRect(0, 0, width, 12);
  context.textBaseline = "alphabetic";
  context.font = `700 30px ${SANS}`;
  context.fillStyle = INK_DIM;
  context.fillText(clip(context, face.title.toUpperCase(), width - 220), 24, 60);
  if (face.code) {
    context.font = `700 30px ${MONO}`;
    context.fillStyle = face.hue === null ? INK : hueColour(face.hue, 70);
    context.fillText(`#${face.code}`, width - 24 - context.measureText(`#${face.code}`).width, 60);
  }
  context.font = `800 46px ${SANS}`;
  context.fillStyle = TONE_COLOUR[face.tone];
  context.fillText(clip(context, face.headline, width - 48), 24, 128);
  context.font = `500 27px ${MONO}`;
  context.fillStyle = INK;
  face.lines.slice(0, 5).forEach((line, index) => {
    context.fillStyle = index === 0 ? INK : INK_DIM;
    context.fillText(clip(context, line, width - 48), 24, 184 + index * 40);
  });
}

export interface BenchFace {
  order: FactoryOrder | null;
  hue: number;
  /** The piece stands at the bench. */
  docked: boolean;
  diff: RevisionDiff | null;
  /** The name of a produced picture, model or page that is the delivery. */
  produced: string;
}

export function paintBench(canvas: HTMLCanvasElement, face: BenchFace, say: Say): void {
  const context = canvas.getContext("2d");
  if (!context) return;
  const { width, height } = canvas;
  context.fillStyle = "#0b0805";
  context.fillRect(0, 0, width, height);
  context.textBaseline = "alphabetic";
  const { order } = face;
  context.fillStyle = order ? hueColour(face.hue) : "#3b2a18";
  context.fillRect(0, 0, width, 18);
  context.font = `700 36px ${SANS}`;
  context.fillStyle = INK_DIM;
  context.fillText(say("bench.title").toUpperCase(), 44, 86);
  if (!order || !order.order) {
    context.font = `700 64px ${SANS}`;
    context.fillStyle = INK_DIM;
    context.fillText(say("bench.empty"), 44, 330);
    return;
  }
  context.font = `700 40px ${MONO}`;
  context.fillStyle = hueColour(face.hue, 70);
  context.fillText(`#${order.code}`, width - 44 - context.measureText(`#${order.code}`).width, 86);

  const delivered = order.state === "delivered";
  const tone = !face.docked ? INK_DIM : delivered ? GOOD : BAD;
  context.font = `800 76px ${SANS}`;
  context.fillStyle = tone;
  context.fillText(clip(context, face.docked ? say("bench.delivered") : say(`bench.state.${order.state}`), width - 88), 44, 200);
  context.font = `600 40px ${SANS}`;
  context.fillStyle = INK;
  wrap(context, order.order.text || order.title, width - 88, 2).forEach((line, index) => context.fillText(line, 44, 276 + index * 52));

  context.font = `700 50px ${MONO}`;
  context.fillStyle = INK;
  const name = face.produced || face.diff?.name || say("plate.no_file");
  context.fillText(clip(context, name, width - 88), 44, 450);
  context.font = `500 32px ${MONO}`;
  context.fillStyle = INK_DIM;
  const facts = [
    say("bench.agent", { agent: order.agent_label }),
    say("bench.changes", { n: order.revisions, files: order.files }),
    order.finished ? say("bench.finished_at", { time: clock(order.finished.at_ms) }) : "",
  ].filter(Boolean);
  context.fillText(clip(context, facts.join("  ·  "), width - 88), 44, 510);
  const check = order.check;
  const verdict = check ? verdictOf(check) : "unread";
  context.fillStyle = verdict === "passed" ? GOOD : verdict === "failed" ? BAD : INK_DIM;
  const checkLine = check
    ? `${say(`plate.check_${verdict}`)} · ${check.summary || check.command.slice(0, 40)} · ${clock(check.at_ms)}`
    : say("bench.no_check");
  context.fillText(clip(context, checkLine, width - 88), 44, 566);
  if (face.docked) {
    context.font = `700 40px ${SANS}`;
    context.fillStyle = AMBER;
    context.fillText(clip(context, say("bench.open_hint"), width - 88), 44, 664);
  }
}

/** A stop's sign: its number and the order its line works on. */
export function paintStopSign(canvas: HTMLCanvasElement, stop: number, order: FactoryOrder | null, hue: number, say: Say): void {
  const context = canvas.getContext("2d");
  if (!context) return;
  const { width, height } = canvas;
  context.fillStyle = "#0d0906";
  context.fillRect(0, 0, width, height);
  context.fillStyle = order ? hueColour(hue) : "#3b2a18";
  context.fillRect(0, 0, 26, height);
  context.textBaseline = "alphabetic";
  context.font = `800 92px ${SANS}`;
  context.fillStyle = INK;
  context.fillText(say("stop.name", { n: stop + 1 }), 56, 116);
  context.font = `600 40px ${SANS}`;
  context.fillStyle = order ? INK : INK_DIM;
  context.fillText(clip(context, order ? `#${order.code} · ${order.agent_label}` : say("stop.idle"), width - 80), 56, 178);
  if (!order) return;
  context.font = `500 32px ${SANS}`;
  context.fillStyle = INK_DIM;
  context.fillText(clip(context, order.title, width - 80), 56, 226);
}

/** An operator's name tag: which agent, which thread, what it is doing. */
export function paintTag(canvas: HTMLCanvasElement, order: FactoryOrder, hue: number, say: Say): void {
  const context = canvas.getContext("2d");
  if (!context) return;
  const { width, height } = canvas;
  context.clearRect(0, 0, width, height);
  context.fillStyle = "rgba(13,9,6,0.86)";
  context.fillRect(0, 0, width, height);
  context.fillStyle = hueColour(hue);
  context.fillRect(0, 0, width, 10);
  context.textBaseline = "alphabetic";
  context.font = `700 44px ${SANS}`;
  context.fillStyle = INK;
  context.fillText(clip(context, order.agent_label, width - 190), 22, 68);
  context.font = `700 40px ${MONO}`;
  context.fillStyle = hueColour(hue, 70);
  context.fillText(`#${order.code}`, width - 22 - context.measureText(`#${order.code}`).width, 68);
  context.font = `500 32px ${SANS}`;
  const tone = order.state === "question" ? AMBER : order.state === "failed" ? BAD : order.state === "delivered" ? GOOD : INK_DIM;
  context.fillStyle = tone;
  context.fillText(clip(context, say(`bench.state.${order.state}`), width - 44), 22, 116);
}
