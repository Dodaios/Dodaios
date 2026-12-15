import { useEffect, useRef } from "react";

import { readVoiceInputLevel } from "@/lib/voiceInputLevel";

/** Below this the microphone hears the room, not a voice. */
const NOISE_FLOOR = 0.035;
/** Above this somebody is speaking. */
const SPEAKING_ON = 0.09;
/** Back under this, and they have stopped. */
const SPEAKING_OFF = 0.045;
/** A pause between two words is shorter than this and does not end the speaking. */
const SPEAKING_HOLD_MS = 320;

/**
 * Quiet speech sits low in the normalised level, so the drawn level is lifted:
 * a normal voice lights the rim clearly and a loud one still has room above it.
 */
export function shapeCallLevel(raw: number): number {
  if (!Number.isFinite(raw) || raw <= NOISE_FLOOR) return 0;
  const span = Math.min(1, (raw - NOISE_FLOOR) / (1 - NOISE_FLOOR));
  return Math.min(1, span ** 0.6);
}

/**
 * The call card's rim follows the microphone.
 *
 * The level arrives about thirty times a second in a ref outside React
 * (lib/voiceInputLevel), so this never renders: one animation frame loop
 * writes `--call-level` (0 to 1) and `data-mic` on the element it is given.
 * `data-mic` is "speaking" while a voice is heard, "quiet" while the
 * microphone is open and hears nothing, and absent when it is not listening.
 * A fast rise makes a consonant land at once; the slower fall keeps the rim
 * from flickering between syllables.
 */
export function useCallLevel<T extends HTMLElement>(listening: boolean) {
  const ref = useRef<T | null>(null);
  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    const clear = () => {
      node.style.removeProperty("--call-level");
      delete node.dataset.mic;
    };
    if (!listening || typeof requestAnimationFrame !== "function") {
      clear();
      return;
    }
    let frame = 0;
    let level = 0;
    let written = "";
    let speaking = false;
    let heardAt = Number.NEGATIVE_INFINITY;
    let last = performance.now();
    node.dataset.mic = "quiet";
    const tick = (now: number) => {
      const dt = Math.min(0.1, Math.max(0, (now - last) / 1000));
      last = now;
      const target = shapeCallLevel(readVoiceInputLevel(now));
      level += (target - level) * (1 - Math.exp(-dt * (target > level ? 26 : 7)));
      const next = level < 0.005 ? "0" : level.toFixed(3);
      if (next !== written) {
        written = next;
        node.style.setProperty("--call-level", next);
      }
      if (level >= SPEAKING_ON) heardAt = now;
      const heard = level >= SPEAKING_ON || (speaking && (level >= SPEAKING_OFF || now - heardAt < SPEAKING_HOLD_MS));
      if (heard !== speaking) {
        speaking = heard;
        node.dataset.mic = heard ? "speaking" : "quiet";
      }
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(frame);
      clear();
    };
  }, [listening]);
  return ref;
}
