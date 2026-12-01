import recording from "../../../../../assets/audio/outgoing-ringback.wav?url";

/** Per-call local output in the desktop WebView when it owns both audio devices. */
export class OutgoingRingback {
  readonly mic: GainNode;
  private readonly gain: GainNode;
  private readonly abort = new AbortController();
  private source: AudioBufferSourceNode | null = null;
  private timer = 0;
  private started = false;

  constructor(private ctx: AudioContext) {
    this.mic = ctx.createGain();
    this.gain = ctx.createGain();
    this.gain.connect(ctx.destination);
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
    this.timer = window.setTimeout(() => void this.load(), 250);
  }

  private async load(): Promise<void> {
    try {
      const response = await fetch(recording, { signal: this.abort.signal });
      if (!response.ok) return;
      const buffer = await this.ctx.decodeAudioData(await response.arrayBuffer());
      await this.play(buffer);
    } catch {
      // A cancelled start or unavailable audio asset leaves the call usable.
      this.stop();
    }
  }

  private async play(buffer: AudioBuffer): Promise<void> {
    if (this.abort.signal.aborted) return;
    try {
      const effects = await fetch("/api/settings/sound-effects", { signal: this.abort.signal });
      if (!effects.ok || (await effects.json()).enabled !== true || this.abort.signal.aborted) return;
      const source = this.ctx.createBufferSource();
      source.buffer = buffer;
      source.connect(this.gain);
      source.onended = () => {
        source.disconnect();
        this.source = null;
        this.timer = window.setTimeout(() => void this.play(buffer), 2400);
      };
      const now = this.ctx.currentTime;
      source.start(now);
      this.source = source;
      // Both prerecorders (PCM and WebRTC) take their input from this gain.
      // Leave speech in the pauses untouched, including the opening words.
      this.mic.gain.setValueAtTime(0, now);
      this.openMicAfter(now + buffer.duration);
    } catch {
      this.stop();
    }
  }

  private openMicAfter(time: number): void {
    this.mic.gain.setValueAtTime(1, time + (this.ctx.outputLatency || 0) + 0.25);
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
      this.mic.gain.cancelScheduledValues(this.ctx.currentTime);
      this.openMicAfter(this.ctx.currentTime);
    }
    this.gain.disconnect();
  }
}
