/** Local timing only. AudioContext render time is mapped to the device's performance clock. */
import { audibleContextTime } from "./playbackTimeline";

export type PacketRange = [packet: number, start: number, end: number];
const WINDOW_MS = 15_000;
const LIMIT = 1024;

class TimingRing {
  private rows: PacketRange[] = [];
  private cursor = 0;

  append(row: PacketRange): void {
    this.rows[this.cursor] = row;
    this.cursor = (this.cursor + 1) % LIMIT;
  }

  window(now: number, durations: boolean): PacketRange[] {
    const ordered = this.rows.slice(this.cursor).concat(this.rows.slice(0, this.cursor));
    return ordered.filter(([, start, end]) =>
      start <= now && (durations ? start : end) >= now - WINDOW_MS
    ).map(([id, start, end]) => [id, Math.max(-WINDOW_MS, Math.round(start - now)),
      durations ? Math.min(WINDOW_MS, Math.round(end)) : Math.min(0, Math.round(end - now))]);
  }
}

export class LivePlaybackMarker {
  private seq = 0;
  private arrivals = new TimingRing();
  private playback = new TimingRing();
  private speechStart: number | null = null;
  private lastContextEnd = -1;
  private lastDeviceEnd = 0;

  arrive(durationMs: number): number {
    const packet = ++this.seq;
    this.arrivals.append([packet, performance.now(), durationMs]);
    return packet;
  }

  rendered(ranges: PacketRange[], ctx: AudioContext): void {
    if (!ranges.length) return;
    const stamp = ctx.getOutputTimestamp?.();
    const offset = stamp && Number.isFinite(stamp.performanceTime) && Number.isFinite(stamp.contextTime)
      ? stamp.performanceTime! - stamp.contextTime! * 1000
      : performance.now() - audibleContextTime(ctx) * 1000;
    for (const [packet, start, end] of ranges) {
      // Consecutive render quanta touch. Sampling jitter in two hardware-clock
      // readings must not manufacture a gap or an overlap at their boundary.
      const estimate = offset + start * 1000;
      const at = Math.abs(start - this.lastContextEnd) < 1e-7 &&
        Math.abs(estimate - this.lastDeviceEnd) < 40 ? this.lastDeviceEnd : estimate;
      this.lastDeviceEnd = at + (end - start) * 1000;
      this.lastContextEnd = end;
      this.playback.append([packet, at, this.lastDeviceEnd]);
    }
  }

  speech(active: boolean): void {
    if (active) this.speechStart ??= performance.now();
    else if (this.speechStart !== null) {
      this.playback.append([0, this.speechStart, performance.now()]);
      this.speechStart = null;
    }
  }

  snapshot() {
    const now = performance.now();
    const playback = this.playback.window(now, false);
    if (this.speechStart !== null) {
      if (playback.length === LIMIT) playback.shift();
      playback.push([0, Math.max(-WINDOW_MS, Math.round(this.speechStart - now)), 0]);
    }
    return { arrivals: this.arrivals.window(now, true), playback };
  }
}
