/** A local, non-speech acknowledgement on the call's existing audio context. */
export function playListeningCue(ctx: AudioContext, volume: number): () => void {
  const voices: OscillatorNode[] = [];
  const gains: GainNode[] = [];
  let stopped = false;
  const stop = () => {
    if (stopped) return;
    stopped = true;
    for (const voice of voices) {
      voice.onended = null;
      voice.disconnect();
      try { voice.stop(); }
      catch { /* A partially constructed oscillator may not have started. */ }
    }
    for (const gain of gains) {
      gain.disconnect();
    }
  };
  try {
    if (ctx.state !== "running" || !Number.isFinite(volume) || volume <= 0) return stop;
    const now = ctx.currentTime;
    const peak = 0.11 * Math.min(1, volume);
    // Ascending D-major bell (F#5 -> A5) harmonized with the D-major outgoing ringback.
    const notes = [
      { frequency: 739.99, offset: 0, duration: 0.28, level: 0.85 },
      { frequency: 880.0, offset: 0.065, duration: 0.34, level: 1.0 },
    ];
    for (const note of notes) {
      const start = now + note.offset;
      const end = start + note.duration;
      const gain = ctx.createGain();
      gains.push(gain);
      gain.gain.setValueAtTime(0, start);
      gain.gain.linearRampToValueAtTime(peak * note.level, start + 0.01);
      gain.gain.exponentialRampToValueAtTime(0.0001, end);
      gain.connect(ctx.destination);
      const voice = ctx.createOscillator();
      voices.push(voice);
      voice.frequency.value = note.frequency;
      voice.connect(gain);
      voice.start(start);
      voice.stop(end);
    }
    voices[voices.length - 1].onended = stop;
  } catch (error) {
    // Readiness feedback must never fail a working microphone connection.
    console.debug("Listening cue unavailable", error);
    stop();
  }
  return stop;
}
