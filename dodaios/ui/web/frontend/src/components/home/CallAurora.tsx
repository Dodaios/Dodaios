import { useEffect, useRef, useState } from "react";

import { createCallAuroraRenderer } from "@/components/home/callAuroraRenderer";
import { createVoiceFollower } from "@/components/home/voiceFollower";
import { releaseWebglContext } from "@/hooks/useWebglSurface";
import { cn } from "@/lib/utils";
import { readVoiceInputLevel } from "@/lib/voiceInputLevel";
import { voiceOutputLevelRef } from "@/lib/voiceOutputLevel";
import type { VoiceState } from "@/store/events";

/**
 * Full-bleed fluid aurora sitting behind the docked voice call card and
 * composer. Driven at 60 fps directly from live microphone and playback
 * levels (no React re-renders per frame), falling back gracefully to animated
 * CSS light pools where WebGL is unavailable.
 */
export function CallAurora({
  active,
  state,
  className,
}: {
  active: boolean;
  state: VoiceState | "ringing";
  className?: string;
}) {
  const [webgl, setWebgl] = useState(webglAvailable);
  return (
    <div
      aria-hidden
      data-testid="call-aurora"
      data-renderer={webgl ? "webgl" : "css"}
      data-state={state}
      className={cn("call-dock-aurora pointer-events-none", className)}
    >
      {webgl ? (
        <ShaderAurora active={active} state={state} onUnavailable={() => setWebgl(false)} />
      ) : (
        <CssAurora active={active} state={state} />
      )}
    </div>
  );
}

function webglAvailable(): boolean {
  return typeof window !== "undefined" && typeof window.WebGLRenderingContext !== "undefined";
}

function prefersReducedMotion(): boolean {
  return (
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

const POWER_TAU_S = 0.42;
const THINK_TAU_S = 0.35;
const SPEAKER_TAU_S = 0.45;
const SWEEP_SPEED = 1.15;

/**
 * Organic fallback speech cadence ONLY for playback engines that do not expose
 * a live output level tap (`voiceOutputLevelRef.current === null`) while
 * `state === "speaking"`. Whenever a real tap exists, real levels win 100%.
 */
function syntheticSpeakingLevel(phase: number): number {
  const wave = 0.5 + 0.5 * Math.sin(phase * 3.7) * Math.cos(phase * 1.45);
  const syllable = 0.5 + 0.5 * Math.sin(phase * 7.4 + 1.2);
  return 0.26 + 0.38 * wave + 0.22 * syllable;
}

function sampleLevels(now: number, state: VoiceState | "ringing", phase: number): {
  input: number;
  output: number;
  speakerTarget: number;
} {
  const input = readVoiceInputLevel(now);
  const rawOutput = voiceOutputLevelRef.current;
  const output =
    rawOutput !== null
      ? rawOutput
      : state === "speaking"
        ? syntheticSpeakingLevel(phase)
        : 0;

  let speakerTarget = 0;
  if (state === "speaking" || output > input + 0.06) {
    speakerTarget = 1;
  } else if (state === "listening" && input > 0.04) {
    speakerTarget = -1;
  } else if (state === "thinking" || state === "connecting") {
    speakerTarget = 0.35;
  }
  return { input, output, speakerTarget };
}

const pendingReleases = new Map<HTMLCanvasElement, number>();

function ShaderAurora({
  active,
  state,
  onUnavailable,
}: {
  active: boolean;
  state: VoiceState | "ringing";
  onUnavailable: () => void;
}) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const activeRef = useRef(active);
  const stateRef = useRef(state);
  const wakeRef = useRef<() => void>(() => {});
  const unavailableRef = useRef(onUnavailable);

  useEffect(() => {
    unavailableRef.current = onUnavailable;
  }, [onUnavailable]);

  useEffect(() => {
    activeRef.current = active;
    stateRef.current = state;
    wakeRef.current();
  }, [active, state]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const pending = pendingReleases.get(canvas);
    if (pending !== undefined) {
      window.clearTimeout(pending);
      pendingReleases.delete(canvas);
    }
    const renderer = createCallAuroraRenderer(canvas);
    if (!renderer) {
      unavailableRef.current();
      return;
    }

    const reduced = prefersReducedMotion();
    const inputFollower = createVoiceFollower();
    const outputFollower = createVoiceFollower();
    let time = 8;
    let clock = 0;
    let power = 0;
    let think = 0;
    let speaker = 0;
    let sweepPhase = 0;
    let energy = 0;
    let pulse = 0;
    let light = false;
    let sinceTheme = 0;
    let last = -1;
    let frame = 0;
    let running = false;

    const readTheme = () => {
      light = canvas.closest(".dark") === null;
    };

    const draw = () =>
      renderer.render({
        time,
        energy,
        pulse,
        speaker,
        think,
        sweep: Math.sin(sweepPhase),
        power,
        light,
      });

    const tick = (now: number) => {
      const dt = last < 0 ? 0 : Math.min(0.1, (now - last) / 1000);
      last = now;
      clock += dt;

      const live = activeRef.current;
      const curState = stateRef.current;
      const { input, output, speakerTarget } = live
        ? sampleLevels(now, curState, clock)
        : { input: 0, output: 0, speakerTarget: 0 };

      const inSig = inputFollower.step(dt, input);
      const outSig = outputFollower.step(dt, output);
      const thinkingNow = live && (curState === "thinking" || curState === "connecting");

      power += ((live ? 1 : 0) - power) * (1 - Math.exp(-dt / POWER_TAU_S));
      think += ((thinkingNow ? 1 : 0) - think) * (1 - Math.exp(-dt / THINK_TAU_S));
      speaker += (speakerTarget - speaker) * (1 - Math.exp(-dt / SPEAKER_TAU_S));

      const voiceEnergy = Math.max(inSig.level, outSig.level);
      const thinkEnergy = think * (0.28 + 0.1 * Math.sin(clock * 2.1));
      const idleFloor = live ? 0.16 + 0.04 * Math.sin(clock * 1.1) : 0;
      energy = Math.max(voiceEnergy, thinkEnergy, idleFloor);
      pulse = Math.max(inSig.pulse, outSig.pulse);

      sweepPhase += dt * (SWEEP_SPEED + think * 0.55);
      time += dt * (0.45 + energy * 1.9 + pulse * 0.65 + think * 0.5);

      sinceTheme += dt;
      if (sinceTheme > 0.5) {
        sinceTheme = 0;
        readTheme();
      }

      if (!live && power < 0.002 && energy < 0.002 && pulse < 0.002) {
        power = 0;
        energy = 0;
        pulse = 0;
        draw();
        running = false;
        return;
      }
      draw();
      frame = requestAnimationFrame(tick);
    };

    const wake = () => {
      if (reduced || typeof requestAnimationFrame === "undefined") {
        power = activeRef.current ? 1 : 0;
        think = activeRef.current && (stateRef.current === "thinking" || stateRef.current === "connecting") ? 1 : 0;
        energy = activeRef.current ? 0.34 : 0;
        pulse = 0;
        speaker = stateRef.current === "speaking" ? 0.8 : -0.2;
        readTheme();
        draw();
        return;
      }
      if (running) return;
      running = true;
      last = -1;
      frame = requestAnimationFrame(tick);
    };
    wakeRef.current = wake;

    const fit = () => {
      const box = canvas.getBoundingClientRect();
      if (renderer.resize(box.width, box.height) && !running) draw();
    };
    readTheme();
    fit();
    draw();
    wake();

    const resizeObserver = typeof ResizeObserver !== "undefined" ? new ResizeObserver(fit) : null;
    resizeObserver?.observe(canvas);
    const themeObserver =
      typeof MutationObserver !== "undefined"
        ? new MutationObserver(() => {
            readTheme();
            if (!running) draw();
          })
        : null;
    themeObserver?.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["class", "style", "data-theme"],
    });

    const onLost = (event: Event) => {
      event.preventDefault();
      cancelAnimationFrame(frame);
      running = false;
      unavailableRef.current();
    };
    canvas.addEventListener("webglcontextlost", onLost);

    return () => {
      wakeRef.current = () => {};
      cancelAnimationFrame(frame);
      running = false;
      resizeObserver?.disconnect();
      themeObserver?.disconnect();
      canvas.removeEventListener("webglcontextlost", onLost);
      renderer.dispose();
      pendingReleases.set(
        canvas,
        window.setTimeout(() => {
          pendingReleases.delete(canvas);
          releaseWebglContext(canvas);
        }, 0),
      );
    };
  }, []);

  return <canvas ref={canvasRef} className="absolute inset-0 h-full w-full" />;
}

/** Voice-reactive CSS fallback matching the same 4-tone cool spectrum. */
const CSS_LOBES = [
  { x: 28, width: "62%", height: "86%", token: "--call-aurora-sapphire-rgb", alpha: 0.34, speed: 0.42, phase: 0, drift: 7 },
  { x: 16, width: "48%", height: "76%", token: "--call-aurora-indigo-rgb", alpha: 0.3, speed: 0.34, phase: 1.8, drift: 6 },
  { x: 74, width: "54%", height: "82%", token: "--call-aurora-mint-rgb", alpha: 0.3, speed: 0.38, phase: 3.4, drift: 9 },
  { x: 52, width: "46%", height: "64%", token: "--call-aurora-cyan-rgb", alpha: 0.28, speed: 0.65, phase: 5.1, drift: 11 },
] as const;

function lobeGradient(token: string, alpha: number): string {
  const stops = [
    [1, 0],
    [0.72, 22],
    [0.42, 44],
    [0.16, 66],
    [0, 86],
  ]
    .map(([k, at]) => `rgb(var(${token}) / ${(alpha * k).toFixed(3)}) ${at}%`)
    .join(", ");
  return `radial-gradient(ellipse 52% 62% at 50% 72%, ${stops})`;
}

function CssAurora({ active, state }: { active: boolean; state: VoiceState | "ringing" }) {
  const refs = useRef<(HTMLDivElement | null)[]>([]);

  useEffect(() => {
    const els = refs.current.filter((el): el is HTMLDivElement => el !== null);
    if (!active || prefersReducedMotion() || typeof requestAnimationFrame === "undefined") {
      els.forEach((el) => {
        el.style.opacity = active ? "0.7" : "0";
        el.style.transform = "translateX(-50%)";
      });
      return;
    }

    const inputFollower = createVoiceFollower();
    const outputFollower = createVoiceFollower();
    const sway = CSS_LOBES.map((l) => l.phase);
    let clock = 0;
    let last = -1;
    let frame = 0;

    const tick = (now: number) => {
      const dt = last < 0 ? 0 : Math.min(0.1, (now - last) / 1000);
      last = now;
      clock += dt;
      const { input, output } = sampleLevels(now, state, clock);
      const level = Math.max(
        inputFollower.step(dt, input).level,
        outputFollower.step(dt, output).level,
        state === "thinking" || state === "connecting" ? 0.28 + 0.1 * Math.sin(clock * 2.1) : 0.14,
      );
      CSS_LOBES.forEach((lobe, i) => {
        const el = els[i];
        if (!el) return;
        sway[i] += dt * lobe.speed * (1 + level * 1.8);
        const dx = Math.sin(sway[i]) * (lobe.drift + level * 6);
        const sx = 1 + level * 0.18;
        const sy = 1 + level * 0.34;
        el.style.opacity = Math.min(1, 0.45 + level * 0.55).toFixed(3);
        el.style.transform = `translateX(calc(-50% + ${dx.toFixed(2)}%)) scale(${sx.toFixed(3)}, ${sy.toFixed(3)})`;
      });
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [active, state]);

  return (
    <>
      {CSS_LOBES.map((lobe, i) => (
        <div
          key={lobe.token}
          ref={(el) => {
            refs.current[i] = el;
          }}
          className={cn(
            "absolute bottom-0 origin-bottom will-change-[transform,opacity]",
            !active && "transition-[opacity,transform] duration-500 ease-out",
          )}
          style={{
            left: `${lobe.x}%`,
            width: lobe.width,
            height: lobe.height,
            transform: "translateX(-50%)",
            opacity: active ? 0.7 : 0,
            background: lobeGradient(lobe.token, lobe.alpha),
            filter: "blur(26px)",
          }}
        />
      ))}
    </>
  );
}
