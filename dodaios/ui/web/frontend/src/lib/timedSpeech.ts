import type { AudioInterval } from "./playbackTimeline";
import { publishTimedSpeechPlayback, spokenWordEnd } from "./speechPlayback";

type SafeParseResult<T> =
  | { success: true; data: T }
  | { success: false; error: Error };

interface FrameValidator<T> {
  parse(value: unknown): T;
  safeParse(value: unknown): SafeParseResult<T>;
}

function makeFrameValidator<T>(validate: (value: unknown) => T | null): FrameValidator<T> {
  return {
    parse(value: unknown): T {
      const data = validate(value);
      if (data === null) throw new Error("Timed speech frame failed validation");
      return data;
    },
    safeParse(value: unknown): SafeParseResult<T> {
      const data = validate(value);
      return data === null
        ? { success: false, error: new Error("Timed speech frame failed validation") }
        : { success: true, data };
    },
  };
}

function isNonNegativeInt(v: unknown): v is number {
  return typeof v === "number" && Number.isInteger(v) && v >= 0;
}

function isNonNegativeFinite(v: unknown): v is number {
  return typeof v === "number" && Number.isFinite(v) && v >= 0;
}

export interface TimedAudio {
  type: "audio_timed";
  epoch: number;
  audio: string;
  sample_rate: number;
  start_ms: number;
  end_ms: number;
}

export const TimedAudioFrame: FrameValidator<TimedAudio> = makeFrameValidator((raw) => {
  if (typeof raw !== "object" || raw === null || Array.isArray(raw)) return null;
  const v = raw as Record<string, unknown>;
  if (v.type !== "audio_timed") return null;
  if (!isNonNegativeInt(v.epoch)) return null;
  if (typeof v.audio !== "string" || v.audio.length > 1_400_000) return null;
  if (typeof v.sample_rate !== "number" || !Number.isInteger(v.sample_rate)) return null;
  if (v.sample_rate < 8000 || v.sample_rate > 192000) return null;
  if (!isNonNegativeFinite(v.start_ms) || !isNonNegativeFinite(v.end_ms)) return null;
  if (v.end_ms <= v.start_ms) return null;
  return {
    type: "audio_timed",
    epoch: v.epoch,
    audio: v.audio,
    sample_rate: v.sample_rate,
    start_ms: v.start_ms,
    end_ms: v.end_ms,
  };
});

export interface TimedText {
  type: "speech_timing";
  epoch: number;
  line_id: string;
  text: string;
  char_start: number;
  char_end: number;
  start_ms: number;
  end_ms: number;
}

export const TimedTextFrame: FrameValidator<TimedText> = makeFrameValidator((raw) => {
  if (typeof raw !== "object" || raw === null || Array.isArray(raw)) return null;
  const v = raw as Record<string, unknown>;
  if (v.type !== "speech_timing") return null;
  if (!isNonNegativeInt(v.epoch)) return null;
  if (typeof v.line_id !== "string" || v.line_id.length < 1 || v.line_id.length > 512) return null;
  if (typeof v.text !== "string" || v.text.length > 128_000) return null;
  if (!isNonNegativeInt(v.char_start) || !isNonNegativeInt(v.char_end)) return null;
  if (!isNonNegativeFinite(v.start_ms) || !isNonNegativeFinite(v.end_ms)) return null;
  if (v.end_ms <= v.start_ms || v.char_end > v.text.length || v.char_end <= v.char_start) return null;
  return {
    type: "speech_timing",
    epoch: v.epoch,
    line_id: v.line_id,
    text: v.text,
    char_start: v.char_start,
    char_end: v.char_end,
    start_ms: v.start_ms,
    end_ms: v.end_ms,
  };
});

type Line = { text: string; chars: number; cues: TimedText[] };

/** Match timestamped fragments against intervals the device actually played. */
export class TimedSpeechTracker {
  private lines = new Map<string, Line>();
  private heard: AudioInterval[] = [];

  clear(): void {
    // Published positions survive an interruption; pending cues never do.
    this.lines.clear();
    this.heard = [];
  }

  text(cue: TimedText): void {
    let line = this.lines.get(cue.line_id);
    if (!line || !cue.text.startsWith(line.text)) {
      line = { text: cue.text, chars: 0, cues: [] };
      this.lines.set(cue.line_id, line);
    }
    line.text = cue.text;
    const existingIdx = line.cues.findIndex(
      old => old.char_start === cue.char_start && old.char_end === cue.char_end,
    );
    if (existingIdx < 0) {
      line.cues.push(cue);
      line.cues.sort((a, b) => a.char_start - b.char_start);
    } else if (cue.char_end > line.chars) {
      line.cues[existingIdx] = cue;
    }
    while (this.lines.size > 128) this.lines.delete(this.lines.keys().next().value!);
    this.project(cue.line_id, line);
  }

  played(intervals: AudioInterval[]): void {
    for (const span of intervals) {
      const last = this.heard.at(-1);
      if (last && span.startMs <= last.endMs + 2.0 && span.startMs >= last.startMs) {
        last.endMs = Math.max(last.endMs, span.endMs);
      } else this.heard.push({ ...span });
    }
    // One minute covers late captions without retaining a call's audio history.
    const oldest = (this.heard.at(-1)?.endMs ?? 0) - 60_000;
    this.heard = this.heard.filter(span => span.endMs >= oldest).slice(-4096);
    for (const [id, line] of this.lines) this.project(id, line);
  }

  private project(id: string, line: Line): void {
    for (const cue of line.cues) {
      if (cue.char_start > line.chars) break;
      const span = this.heard.find(range => range.startMs <= cue.end_ms && range.endMs > cue.start_ms);
      if (!span) break;
      const fraction = Math.min(1, Math.max(0, (span.endMs - cue.start_ms) / (cue.end_ms - cue.start_ms)));
      // Provider intervals may span more than one word. Interpolate only
      // inside that measured fragment, never at a global characters/sec rate.
      const fragment = line.text.slice(cue.char_start, cue.char_end);
      const position = fraction === 1 ? fragment.length :
        spokenWordEnd(fragment, Math.min(fragment.length - 1, Math.floor(fraction * fragment.length)));
      line.chars = Math.max(line.chars, cue.char_start + position);
      if (fraction < 1) break;
    }
    publishTimedSpeechPlayback(id, line.text, line.chars);
  }
}
