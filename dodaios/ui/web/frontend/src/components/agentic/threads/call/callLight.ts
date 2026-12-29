import type { VoiceCall } from "@/lib/cliVoiceApi";

/**
 * How bright the edge of the message box is during a call, whose voice it
 * shows, and how high the three microphone bars stand.
 */
export interface Light {
  /** Brightness of the edge. */
  glow: number;
  /** 0: the person's colour, 1: the agent's. */
  agent: number;
  /** Three bands of the microphone, 0 to 1. The agent's voice does not move them. */
  bars: readonly [number, number, number];
}

export const DARK: Light = { glow: 0, agent: 0, bars: [0, 0, 0] };

const OPEN_MIC = 0.07;
const PERSON = 0.33;
const AGENT = 0.42;

/** Seconds until about two thirds of a change is done. */
const RISE_S = 0.15;
const FALL_S = 0.25;
const COLOUR_S = 0.48;
const BAR_RISE_S = 0.05;
const BAR_FALL_S = 0.08;

/** While the call connects, or the agent works, a glint sets out around the box every so many seconds. */
const GLINT = 0.24;
const glint = (s: number, every: number) => GLINT * Math.exp(-((((s % every) - 0.3) / 0.16) ** 2));

const toward = (from: number, to: number, dt: number, tau: number) => to + (from - to) * Math.exp(-dt / tau);

/** No agent reports how loud it speaks, so its light swells at the pace of speech. */
function speech(s: number): number {
  const syllables = 0.5 + 0.5 * Math.sin(s * 14 + 2.2 * Math.sin(s * 3.1));
  const phrase = Math.min(1, Math.max(0, 1.6 + 1.9 * Math.sin(s * 1.3)));
  return (0.35 + 0.65 * syllables) * (0.45 + 0.55 * phrase);
}

/** One step of the light: `mic` is the microphone's level, `s` a running clock and `dt` the time since the last step. */
export function stepLight(light: Light, phase: VoiceCall["phase"], mic: number, s: number, dt: number): Light {
  const heard = phase === "listening" ? Math.min(1, mic) : 0;
  const glow = phase === "speaking" ? AGENT * (0.4 + 0.6 * speech(s))
    : phase === "listening" ? OPEN_MIC + (PERSON - OPEN_MIC) * Math.min(1, heard * 1.5)
      : phase === "starting" ? OPEN_MIC + glint(s, 1.3)
        : phase === "working" ? OPEN_MIC + glint(s, 2.8) : 0;
  const bands = [heard, heard * (0.55 + 0.3 * Math.sin(s * 9)), heard * (0.25 + 0.2 * Math.sin(s * 6 + 1))];
  const bar = (i: number) => toward(light.bars[i], bands[i], dt, bands[i] > light.bars[i] ? BAR_RISE_S : BAR_FALL_S);
  return {
    glow: toward(light.glow, glow, dt, glow > light.glow ? RISE_S : FALL_S),
    // The colour stays with whoever spoke last while the light goes out.
    agent: phase === "speaking" || phase === "listening" || phase === "starting"
      ? toward(light.agent, phase === "speaking" ? 1 : 0, dt, COLOUR_S) : light.agent,
    bars: [bar(0), bar(1), bar(2)],
  };
}
