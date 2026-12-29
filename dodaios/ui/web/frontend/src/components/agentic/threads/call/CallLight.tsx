import { useEffect, useRef, type RefObject } from "react";
import { useDocumentVisible } from "@/hooks/useDocumentVisible";
import { useThemeValue } from "@/hooks/useTheme";
import type { VoiceCall } from "@/lib/cliVoiceApi";
import { readVoiceInputLevel } from "@/lib/voiceInputLevel";
import { usePrefersReducedMotion } from "@/lib/windowActivity";
import { DARK, stepLight, type Light } from "./callLight";
import { drawGlow, FAINT, GLOW_H, GLOW_W, type GlowColours } from "./glow";
import "./threadCall.css";

const FRAME_MS = 1000 / 24;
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
 * The light of a call: a glow behind the message box's top edge, and the
 * microphone bars in the "End call" button, both drawn by one loop outside
 * React. Blue is the person, the warm pair is the agent.
 */
export function CallLight({ call, bars, lift }: { call: VoiceCall; bars: RefObject<HTMLSpanElement>; lift: number }) {
  const canvas = useRef<HTMLCanvasElement | null>(null);
  const light = useRef<Light>(DARK);
  const now = useRef(call);
  now.current = call;
  const visible = useDocumentVisible();
  const still = usePrefersReducedMotion();
  const theme = useThemeValue();
  const phase = still ? call.phase : "";

  useEffect(() => {
    const ctx = canvas.current?.getContext("2d", { willReadFrequently: true });
    if (!ctx || !visible) return;
    const colours: GlowColours = { person: channels("--accent", ctx), agent: channels("--call-agent", ctx), agentEdge: channels("--call-agent-edge", ctx) };
    const image = ctx.createImageData(GLOW_W, GLOW_H);
    const paint = (s: number) => {
      drawGlow(image, light.current, colours, s, lift);
      ctx.putImageData(image, 0, 0);
      light.current.bars.forEach((level, i) => {
        const bar = bars.current?.children[i] as HTMLElement | undefined;
        if (bar) bar.style.height = `${BAR_REST + (BAR_FULL - BAR_REST) * level}px`;
      });
    };
    if (still) {
      light.current = stepLight(light.current, now.current.phase, 0, 0, 10);
      paint(0);
      return;
    }
    let frame = 0;
    let last = 0;
    let skipped = false;
    const run = (ms: number) => {
      frame = requestAnimationFrame(run);
      if (ms - last < FRAME_MS - 2) return;
      const dt = last ? Math.min(0.2, (ms - last) / 1000) : 0;
      last = ms;
      const { phase: at, level } = now.current;
      light.current = stepLight(light.current, at, Math.max(level, readVoiceInputLevel()), ms / 1000, dt);
      skipped = light.current.glow < FAINT && !skipped;
      if (!skipped) paint(ms / 1000);
    };
    frame = requestAnimationFrame(run);
    return () => cancelAnimationFrame(frame);
  }, [visible, still, theme, phase, bars, lift]);

  return <canvas ref={canvas} width={GLOW_W} height={GLOW_H} aria-hidden data-testid="thread-call-glow"
    className="pointer-events-none absolute bottom-full left-1/2 max-w-full -translate-x-1/2" />;
}

/** The three bars of the microphone; three dots that fill up while the call connects. */
export function CallBars({ bars, connecting }: { bars: RefObject<HTMLSpanElement>; connecting: boolean }) {
  return <span ref={bars} aria-hidden className="call-bars" data-connecting={connecting || undefined}><i /><i /><i /></span>;
}
