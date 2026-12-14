// Native dictation continues when a browser call is held. Its input meter
// must not inherit the call's ownership flag, playback or state transitions.
let latest = 0;
let updatedAt = -Infinity;
let peak = 0;
let peakAt = -Infinity;

export function clearDictationLevel(): void {
  latest = peak = 0;
  updatedAt = peakAt = -Infinity;
}

export function setDictationLevel(input: number, now = performance.now()): void {
  latest = input;
  updatedAt = now;
  // A short consonant and the following silence may arrive in the same paint.
  if (input >= peak || now - peakAt > 50) {
    peak = input;
    peakAt = now;
  }
}

export function readDictationLevel(now: number): number {
  // The backend refreshes a steady signal at least every 200 ms.
  if (now - updatedAt > 300) return 0;
  return now - peakAt <= 50 ? peak : latest;
}
