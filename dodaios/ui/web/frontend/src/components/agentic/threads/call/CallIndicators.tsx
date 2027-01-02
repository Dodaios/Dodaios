import { useEffect, useRef, type RefObject } from "react";
import { useDocumentVisible } from "@/hooks/useDocumentVisible";
import { useThemeValue } from "@/hooks/useTheme";
import type { VoiceCall } from "@/lib/cliVoiceApi";
import { readVoiceInputLevel } from "@/lib/voiceInputLevel";
import { usePrefersReducedMotion } from "@/lib/windowActivity";
import { DARK, stepLight, type Light } from "./callLight";
import { drawEdge, measureEdge, REACH, type Edge, type EdgeColours, type Moment } from "./edgeLight";
import "./threadCall.css";

const FRAME_MS = 1000 / 24;
/** So many frames until a syllable has run around the box. */
const MOMENTS = 20;
const BAR_REST = 4.5;
const BAR_FULL = 13;

/** A colour token (`212 100% 62%`) as channels, painted by the browser itself. */
function channels(token: string, ctx: CanvasRenderingContext2D): readonly [number, number, number] {
  ctx.fillStyle = `hsl(${getComputedStyle(document.documentElement).getPropertyValue(token).trim()})`;
  ctx.fillRect(0, 0, 1, 1);
  const [r, g, b] = ctx.getImageData(0, 0, 1, 1).data;
  return [r, g, b];
}

/**
 * The light of a call: the message box's own edge, and the microphone bars in
 * the "End call" button, both drawn by one loop outside React. Blue is the
 * person, the warm pair is the agent. Lies over the box it is a sibling of.
 */
export function CallLight({ call, bars }: { call: VoiceCall; bars: RefObject<HTMLSpanElement> }) {
  const canvas = useRef<HTMLCanvasElement | null>(null);
  const light = useRef<Light>(DARK);
  const now = useRef(call);
  now.current = call;
  const visible = useDocumentVisible();
  const still = usePrefersReducedMotion();
  const theme = useThemeValue();
  const phase = still ? call.phase : "";

  useEffect(() => {
    const el = canvas.current;
    const box = el?.parentElement;
    const ctx = el?.getContext("2d", { willReadFrequently: true });
    if (!el || !box || !ctx || !visible) return;
    const colours: EdgeColours = { person: channels("--accent", ctx), agent: channels("--call-agent", ctx), agentEnd: channels("--call-agent-edge", ctx) };
    let past: Moment[] = Array.from({ length: still ? 1 : MOMENTS }, () => light.current);
    let edge: Edge | null = null;
    let image = ctx.createImageData(1, 1);
    const paint = () => {
      if (!edge) return;
      drawEdge(new Uint32Array(image.data.buffer), edge, past, colours);
      ctx.putImageData(image, 0, 0);
    };
    const measure = () => {
      const width = box.offsetWidth, height = box.offsetHeight;
      if (!width || !height) return;
      const scale = Math.min(1.5, window.devicePixelRatio || 1);
      el.width = Math.round((width + 2 * REACH) * scale);
      el.height = Math.round((height + 2 * REACH) * scale);
      image = ctx.createImageData(el.width, el.height);
      edge = measureEdge(width, height, scale);
      paint();
    };
    const step = (s: number, dt: number) => {
      const { phase: at, level } = now.current;
      light.current = stepLight(light.current, at, still ? 0 : Math.max(level, readVoiceInputLevel()), s, dt);
      light.current.bars.forEach((height, i) => {
        const bar = bars.current?.children[i] as HTMLElement | undefined;
        if (bar) bar.style.height = `${BAR_REST + (BAR_FULL - BAR_REST) * height}px`;
      });
    };
    if (still) {
      step(0, 10);
      past = [light.current];
    }
    measure();
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    observer?.observe(box);
    let frame = 0;
    let last = 0;
    const run = (ms: number) => {
      frame = requestAnimationFrame(run);
      if (ms - last < FRAME_MS - 2) return;
      step(ms / 1000, last ? Math.min(0.2, (ms - last) / 1000) : 0);
      last = ms;
      past.pop();
      past.unshift(light.current);
      // Nobody speaks: the edge stands still and costs nothing.
      if (past.some((then) => Math.abs(then.glow - light.current.glow) > 0.002 || Math.abs(then.agent - light.current.agent) > 0.01)) paint();
    };
    if (!still) frame = requestAnimationFrame(run);
    return () => { cancelAnimationFrame(frame); observer?.disconnect(); };
  }, [visible, still, theme, phase, bars]);

  return <canvas ref={canvas} aria-hidden data-testid="thread-call-light" className="pointer-events-none absolute z-10"
    style={{ inset: -REACH, width: `calc(100% + ${2 * REACH}px)`, height: `calc(100% + ${2 * REACH}px)` }} />;
}

/** The three bars of the microphone; three dots that fill up while the call connects. */
export function CallBars({ bars, connecting }: { bars: RefObject<HTMLSpanElement>; connecting: boolean }) {
  return <span ref={bars} aria-hidden className="call-bars" data-connecting={connecting || undefined}><i /><i /><i /></span>;
}
