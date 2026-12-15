// Native dictation continues when a browser call is held. Its input meter
// must not inherit the call's ownership flag, playback or state transitions.
let latest = 0;
let updatedAt = -Infinity;
let peak = 0;
let peakAt = -Infinity;
let history: number[] = [];

export function clearDictationLevel(): void {
  latest = peak = 0;
  updatedAt = peakAt = -Infinity;
  history = [];
}

export function setDictationLevel(input: number, now = performance.now(), frames?: unknown): void {
  history = Array.isArray(frames) && frames.length <= 125 &&
    frames.every((height) => Number.isInteger(height) && height >= 0 && height <= 255)
    ? frames : [];
  latest = input;
  updatedAt = now;
  // A short consonant and the following silence may arrive in the same paint.
  if (input >= peak || now - peakAt > 50) {
    peak = input;
    peakAt = now;
  }
}

/** Rebuild the recorded history in one paint, regardless of skipped frames. */
export function sampleDictationHistory(bars: Float32Array, now: number): boolean {
  if (!history.length) return false;
  bars.fill(0);
  const lag = Math.max(0, Math.floor((now - updatedAt) / 32));
  const start = bars.length - history.length - lag;
  for (let i = Math.max(0, -start); i < history.length; i++) {
    bars[start + i] = history[i]! / 255;
  }
  return true;
}

export function readDictationLevel(now: number): number {
  // The backend refreshes a steady signal at least every 200 ms.
  if (now - updatedAt > 300) return 0;
  return now - peakAt <= 50 ? peak : latest;
}
