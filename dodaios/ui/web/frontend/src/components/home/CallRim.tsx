import { useEffect, useRef } from "react";

import { readVoiceInputLevel } from "@/lib/voiceInputLevel";
import { voiceOutputLevelRef } from "@/lib/voiceOutputLevel";
import type { VoiceState } from "@/store/events";

/**
 * What the call card's rim says.
 *
 *   - `listening`: the microphone is open. A faint line while it hears
 *     nothing; a voice lights the rim from the middle of the top edge down
 *     both sides, and how far it reaches is how loud the person speaks: a
 *     quiet voice stays on the top edge, a loud one comes round to the bottom.
 *   - `muted`: it is the person's turn and nobody can hear them. A still red
 *     line, so speaking into a closed microphone is not a mystery.
 *   - `thinking`: the assistant is working. A light runs round the card.
 *   - `speaking`: the assistant answers. The whole rim breathes with its voice.
 *   - `connecting`: the call is being set up. The same light, slower and grey.
 *   - `off`: paused, ended, no call.
 */
export type CallRimMode = "off" | "connecting" | "listening" | "muted" | "thinking" | "speaking";

/** The rim's mode for a call state. `muted` only matters while the call listens. */
export function callRimMode(state: VoiceState, muted: boolean): CallRimMode {
  switch (state) {
    case "connecting":
      return "connecting";
    case "listening":
      return muted ? "muted" : "listening";
    case "thinking":
      return "thinking";
    case "speaking":
      return "speaking";
    default:
      return "off";
  }
}

/** Below this the microphone hears the room, not a voice. */
const NOISE_FLOOR = 0.035;
/** Above this somebody is speaking. */
const SPEAKING_ON = 0.09;
/** Back under this, and they have stopped. */
const SPEAKING_OFF = 0.045;
/** A pause between two words is shorter than this and does not end the speaking. */
const SPEAKING_HOLD_MS = 320;

/**
 * The microphone level as the part of the rim it lights.
 *
 * The level that arrives is already logarithmic (dodaios/audio/mic_level.py
 * maps about -72 to -12 dBFS onto 0 to 1), so equal steps are equal steps in
 * loudness and it is drawn almost as it comes: a quiet voice stays on the top
 * edge, a normal one reaches the corners and starts down the sides, a loud
 * one comes round to the bottom. Lifting the quiet end, as a glow needs,
 * would make every voice look loud on a meter.
 */
export function shapeCallLevel(raw: number): number {
  if (!Number.isFinite(raw) || raw <= NOISE_FLOOR) return 0;
  const span = Math.min(1, (raw - NOISE_FLOOR) / (1 - NOISE_FLOOR));
  return Math.min(1, span ** 1.15);
}

/**
 * The card's edge as one closed path that starts in the middle of the top
 * edge and runs clockwise. Starting there is what lets one dash pattern draw
 * a meter that grows down both sides at once, and a light that starts where
 * the person's voice was.
 */
export function rimPath(width: number, height: number, radius: number, inset: number): string {
  const w = Math.max(0, width);
  const h = Math.max(0, height);
  const o = inset;
  const r = Math.max(0, Math.min(radius - inset, (w - 2 * o) / 2, (h - 2 * o) / 2));
  const n = (value: number) => Math.round(value * 100) / 100;
  return [
    `M ${n(w / 2)} ${n(o)}`,
    `H ${n(w - o - r)}`,
    `A ${n(r)} ${n(r)} 0 0 1 ${n(w - o)} ${n(o + r)}`,
    `V ${n(h - o - r)}`,
    `A ${n(r)} ${n(r)} 0 0 1 ${n(w - o - r)} ${n(h - o)}`,
    `H ${n(o + r)}`,
    `A ${n(r)} ${n(r)} 0 0 1 ${n(o)} ${n(h - o - r)}`,
    `V ${n(o + r)}`,
    `A ${n(r)} ${n(r)} 0 0 1 ${n(o + r)} ${n(o)}`,
    "Z",
  ].join(" ");
}

/**
 * The dash pattern of the level meter, on a path 100 units long: `fraction`
 * of each half of the rim, from the middle of the top edge down either side.
 */
export function meterDash(fraction: number): string {
  const reach = Math.max(0, Math.min(1, fraction)) * 50;
  const n = (value: number) => Math.round(value * 100) / 100;
  return `${n(reach)} ${n(100 - 2 * reach)} ${n(reach)} 0`;
}

/**
 * The two ends of the meter as dashes of their own, so they can be drawn
 * brighter: the ends are what moves, and what the eye reads the level from.
 */
export function meterTips(fraction: number, tip: number): { dash: string; offset: string } {
  const reach = Math.max(0, Math.min(1, fraction)) * 50;
  const size = Math.min(tip, reach);
  const n = (value: number) => Math.round(value * 100) / 100;
  return {
    dash: `${n(size)} ${n(100 - 2 * reach)} ${n(size)} ${n(2 * reach - 2 * size)}`,
    offset: `${n(size - reach)}`,
  };
}

/** How far the stroke's centre sits inside the card's edge. */
const INSET = 1.25;
/** The meter's ends, in percent of the rim. */
const METER_TIP = 1;
/** The size used where nothing can be measured (a test's document). */
const FALLBACK = { width: 600, height: 240, radius: 15 };

/** The running light is drawn as overlapping dashes, each a little shorter: a tail that fades. */
const COMET_LAYERS = 14;
/** Its length, in percent of the rim. */
const COMET_TAIL = 30;
const COMET_LENGTHS = Array.from({ length: COMET_LAYERS }, (_, index) => {
  const left = 1 - index / COMET_LAYERS;
  return Math.max(1.2, Math.round(COMET_TAIL * left ** 1.5 * 100) / 100);
});
/** The soft light around its head. */
const COMET_GLOW = 9;
/** Seconds for one round of the card. */
const LOOP_SECONDS = 2.6;
const CONNECTING_SECONDS = 4.2;

/**
 * The rim of the call card: the state of the call, drawn on its edge.
 *
 * Everything moves from one animation frame loop that writes plain attributes
 * on a handful of SVG paths: the levels arrive about thirty times a second in
 * refs outside React (lib/voiceInputLevel, lib/voiceOutputLevel), so nothing
 * here renders. The loop sleeps whenever the rim stands still. Modes fade into
 * each other instead of switching: the meter sinks, the light comes up.
 *
 * The glow is a second drawing under the first, blurred as a whole. It lives
 * in an SVG of its own because a filter on an SVG's root is drawn by every
 * engine, while one on a group inside it is not.
 */
export function CallRim({ mode }: { mode: CallRimMode }) {
  const rootRef = useRef<HTMLSpanElement | null>(null);
  const modeRef = useRef(mode);
  modeRef.current = mode;
  const wakeRef = useRef<() => void>(() => undefined);

  // The path follows the card's size.
  useEffect(() => {
    const root = rootRef.current;
    const host = root?.parentElement;
    if (!root || !host) return;
    const paths = Array.from(root.querySelectorAll("path"));
    const draw = () => {
      const style = getComputedStyle(host);
      const corner = Number.parseFloat(style.borderTopLeftRadius);
      const border = Number.parseFloat(style.borderTopWidth);
      const d = rimPath(
        host.clientWidth || FALLBACK.width,
        host.clientHeight || FALLBACK.height,
        Number.isFinite(corner) && corner > 0 ? corner - (Number.isFinite(border) ? border : 0) : FALLBACK.radius,
        INSET,
      );
      for (const path of paths) path.setAttribute("d", d);
    };
    draw();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(draw);
    observer.observe(host);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const root = rootRef.current;
    if (!root || typeof requestAnimationFrame !== "function") return;
    const one = (name: string) => root.querySelector<SVGPathElement>(`[data-rim="${name}"]`);
    const many = (name: string) => Array.from(root.querySelectorAll<SVGPathElement>(`[data-rim="${name}"] path`));
    const base = one("base");
    const pulse = one("pulse");
    const pulseGlow = one("pulse-glow");
    const meter = one("meter");
    const meterTip = one("meter-tip");
    const meterGlow = one("meter-glow");
    const comets = [
      { group: root.querySelector<SVGGElement>('[data-rim="comet"]'), layers: many("comet"), glow: one("comet-glow"), shift: 0 },
      { group: root.querySelector<SVGGElement>('[data-rim="comet-twin"]'), layers: many("comet-twin"), glow: one("comet-twin-glow"), shift: 50 },
    ];
    for (const comet of comets) {
      comet.layers.forEach((layer, index) => {
        layer.setAttribute("stroke-dasharray", `${COMET_LENGTHS[index]} ${100 - COMET_LENGTHS[index]}`);
      });
      comet.glow?.setAttribute("stroke-dasharray", `${COMET_GLOW} ${100 - COMET_GLOW}`);
    }

    // Only a changed value is written: a rim that stands still touches nothing.
    const written = new Map<Element, Map<string, string>>();
    const write = (node: Element | null | undefined, name: string, value: string) => {
      if (!node) return;
      let mine = written.get(node);
      if (!mine) written.set(node, (mine = new Map()));
      if (mine.get(name) === value) return;
      mine.set(name, value);
      node.setAttribute(name, value);
    };
    const shade = (node: Element | null | undefined, value: number) => {
      write(node, "opacity", value < 0.004 ? "0" : Math.min(1, value).toFixed(3));
    };

    const still = typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
    const now0 = performance.now();
    const state = {
      level: 0, voice: 0, meter: 0, loop: 0, pulse: 0, base: 0, turn: 0, breath: 0,
      heard: false, heardAt: Number.NEGATIVE_INFINITY, last: now0,
    };
    let frame = 0;

    const tick = (now: number) => {
      frame = 0;
      const mode = modeRef.current;
      const dt = Math.min(0.1, Math.max(0, (now - state.last) / 1000));
      state.last = now;
      const toward = (current: number, target: number, seconds: number) =>
        current + (target - current) * (1 - Math.exp(-dt / seconds));

      // The microphone: up at once, down a little slower, so the meter follows
      // the syllables without flickering between them.
      const listening = mode === "listening";
      const heardNow = listening ? shapeCallLevel(readVoiceInputLevel(now)) : 0;
      state.level = toward(state.level, heardNow, heardNow > state.level ? 0.035 : 0.15);
      state.meter = toward(state.meter, listening ? 1 : 0, 0.12);
      if (state.level >= SPEAKING_ON) state.heardAt = now;
      const heard = listening
        && (state.level >= SPEAKING_ON || (state.heard && (state.level >= SPEAKING_OFF || now - state.heardAt < SPEAKING_HOLD_MS)));
      state.heard = heard;
      if (listening) write(root, "data-mic", heard ? "speaking" : "quiet");
      else if (root.hasAttribute("data-mic")) {
        root.removeAttribute("data-mic");
        written.get(root)?.delete("data-mic");
      }

      // The running light: it starts at the top, where the voice was.
      const looping = mode === "thinking" || mode === "connecting";
      if (looping && state.loop < 0.004) state.turn = 0;
      state.loop = toward(state.loop, looping ? 1 : 0, 0.18);
      if (state.loop >= 0.004 && !still) {
        state.turn = (state.turn + (dt * 100) / (mode === "connecting" ? CONNECTING_SECONDS : LOOP_SECONDS)) % 100;
      }

      // The assistant's voice: its measured level where a tap runs, and a calm
      // breath where none does. A breath claims no measurement.
      const talking = mode === "speaking";
      state.pulse = toward(state.pulse, talking ? 1 : 0, 0.2);
      state.breath += dt;
      const tap = voiceOutputLevelRef.current;
      const voiceNow = !talking ? 0
        : tap === null ? (still ? 0.5 : 0.5 + 0.28 * Math.sin(state.breath * 2.6))
          : Math.min(1, tap ** 0.7);
      state.voice = toward(state.voice, voiceNow, voiceNow > state.voice ? 0.07 : 0.28);

      const baseNow = mode === "listening" ? 0.26 : mode === "muted" ? 0.55 : mode === "thinking" ? 0.16 : mode === "connecting" ? 0.14 : 0;
      state.base = toward(state.base, baseNow, 0.18);

      shade(base, state.base);
      // Louder is longer, and also a little thicker and brighter.
      const reach = meterDash(state.level);
      const tips = meterTips(state.level, METER_TIP);
      const lit = state.level > 0.004 ? state.meter : 0;
      write(meter, "stroke-dasharray", reach);
      write(meter, "stroke-width", (2 + 1.75 * state.level).toFixed(2));
      write(meterGlow, "stroke-dasharray", reach);
      write(meterTip, "stroke-dasharray", tips.dash);
      write(meterTip, "stroke-dashoffset", tips.offset);
      write(meterTip, "stroke-width", (2.25 + 2 * state.level).toFixed(2));
      shade(meter, lit);
      shade(meterTip, lit);
      shade(meterGlow, lit * (0.4 + 0.6 * state.level));
      // Where motion is unwanted, the light stands as an even line instead of running.
      const glide = still ? 0 : state.loop;
      for (const comet of comets) {
        shade(comet.group, glide);
        shade(comet.glow, glide * 0.9);
        if (glide < 0.004) continue;
        const head = (state.turn + comet.shift) % 100;
        comet.layers.forEach((layer, index) => {
          write(layer, "stroke-dashoffset", (COMET_LENGTHS[index] - head).toFixed(2));
        });
        write(comet.glow, "stroke-dashoffset", (COMET_GLOW - head).toFixed(2));
      }
      shade(pulse, state.pulse * (0.2 + 0.6 * state.voice) + (still ? state.loop * 0.5 : 0));
      shade(pulseGlow, state.pulse * (0.12 + 0.8 * state.voice));

      const moving = listening || looping || talking
        || state.level > 0.004 || state.meter > 0.004 || state.loop > 0.004 || state.pulse > 0.004
        || Math.abs(state.base - baseNow) > 0.004;
      if (moving) frame = requestAnimationFrame(tick);
    };

    const wake = () => {
      if (frame) return;
      state.last = performance.now();
      frame = requestAnimationFrame(tick);
    };
    wakeRef.current = wake;
    wake();
    return () => {
      if (frame) cancelAnimationFrame(frame);
      frame = 0;
      wakeRef.current = () => undefined;
    };
  }, []);

  useEffect(() => {
    wakeRef.current();
  }, [mode]);

  return (
    <span ref={rootRef} className="call-rim" data-testid="call-rim" data-mode={mode} aria-hidden>
      <svg className="call-rim-glow" focusable="false">
        <path data-rim="pulse-glow" pathLength={100} opacity={0} />
        <path data-rim="meter-glow" pathLength={100} opacity={0} />
        <path data-rim="comet-glow" pathLength={100} opacity={0} />
        <path data-rim="comet-twin-glow" className="call-rim-twin" pathLength={100} opacity={0} />
      </svg>
      <svg className="call-rim-line" focusable="false">
        <path data-rim="base" pathLength={100} opacity={0} />
        <path data-rim="pulse" pathLength={100} opacity={0} />
        <path data-rim="meter" pathLength={100} opacity={0} />
        <path data-rim="meter-tip" pathLength={100} opacity={0} />
        <g data-rim="comet" opacity={0}>
          {COMET_LENGTHS.map((_, index) => (
            <path key={index} data-head={index === COMET_LAYERS - 1 ? "true" : undefined} pathLength={100} />
          ))}
        </g>
        <g data-rim="comet-twin" className="call-rim-twin" opacity={0}>
          {COMET_LENGTHS.map((_, index) => (
            <path key={index} data-head={index === COMET_LAYERS - 1 ? "true" : undefined} pathLength={100} />
          ))}
        </g>
      </svg>
    </span>
  );
}
