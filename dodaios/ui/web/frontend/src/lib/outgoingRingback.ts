import recording from "../../../../../assets/audio/outgoing-ringback.wav?url";

/** Per-call local output in the desktop WebView when it owns both audio devices. */
export class OutgoingRingback {
  readonly mic: GainNode;
  private readonly gain: GainNode;
  private readonly abort = new AbortController();
  private source: AudioBufferSourceNode | null = null;
  private timer = 0;
  private started = false;
  private readonly buffer: Promise<AudioBuffer | null>;

  constructor(private ctx: AudioContext, private onGate?: (until: number) => void) {
    this.mic = ctx.createGain();
    this.gain = ctx.createGain();
    this.gain.connect(ctx.destination);
    // Fetch and decode while the microphone opens. Playback still requires
    // an armed capture graph, a positive volume and enabled sound effects.
    this.buffer = this.load();
  }

  setVolume(volume: number): void {
    if (this.abort.signal.aborted) return;
    this.gain.gain.value = volume;
    if (volume <= 0) {
      if (this.started) this.stop();
      return;
    }
    if (this.started) return;
    this.started = true;
    this.timer = window.setTimeout(() => {
      void this.buffer.then(buffer => { if (buffer) void this.play(buffer, true); });
    }, 250);
  }

  private async load(): Promise<AudioBuffer | null> {
    try {
      const response = await fetch(recording, { signal: this.abort.signal });
      if (!response.ok || this.abort.signal.aborted) return null;
      const bytes = await response.arrayBuffer();
      return this.abort.signal.aborted ? null : await this.ctx.decodeAudioData(bytes);
    } catch {
      // A cancelled start or unavailable audio asset leaves the call usable.
      this.stop();
      return null;
    }
  }

  private async play(buffer: AudioBuffer, first = false): Promise<void> {
    if (this.abort.signal.aborted) return;
    try {
      // The desktop sends a positive ringback volume only for an outgoing
      // call with effects enabled and an unmuted speaker. Recheck changes
      // between pulses without a second HTTP round trip before the first.
      if (!first) {
        const effects = await fetch("/api/settings/sound-effects", { signal: this.abort.signal });
        if (!effects.ok || (await effects.json()).enabled !== true || this.abort.signal.aborted) return;
      }
      const source = this.ctx.createBufferSource();
      source.buffer = buffer;
      source.connect(this.gain);
      source.onended = () => {
        source.disconnect();
        this.source = null;
        this.timer = window.setTimeout(() => void this.play(buffer), 900);
      };
      const now = this.ctx.currentTime;
      source.start(now);
      this.source = source;
      // Both prerecorders (PCM and WebRTC) take their input from this gain.
      // Leave speech in the pauses untouched, including the opening words.
      this.mic.gain.setValueAtTime(0, now);
      const until = now + buffer.duration + (this.ctx.outputLatency || 0) + 0.25;
      this.mic.gain.setValueAtTime(1, until);
      this.onGate?.(until);
    } catch {
      this.stop();
    }
  }

  stop(): void {
    if (this.abort.signal.aborted) return;
    this.abort.abort();
    window.clearTimeout(this.timer);
    if (this.source) {
      this.source.onended = null;
      this.source.stop();
      this.source.disconnect();
      this.source = null;
    }
    // Pickup can also land just after onended, inside the echo guard.
    // Release only the ringback gate. The user's mute is downstream.
    const now = this.ctx.currentTime;
    this.mic.gain.cancelScheduledValues(now);
    this.mic.gain.setValueAtTime(1, now);
    this.onGate?.(now);
    this.gain.disconnect();
  }
}
