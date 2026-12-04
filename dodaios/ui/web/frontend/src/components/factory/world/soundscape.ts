/**
 * Procedural Web Audio industrial soundscape for the subterranean mega-factory.
 *
 * Synthesizes every sound from oscillators, biquad filters, and procedural noise
 * buffers with zero external audio files. Starts disabled by default to respect
 * browser autoplay policies and calm / reduced-motion preferences, and degrades
 * silently in headless or jsdom environments where `AudioContext` is absent.
 */

type CueName =
  | "forgePour"
  | "linotypeClack"
  | "weldingCrackle"
  | "checkPassed"
  | "checkFailed"
  | "approvalPulse"
  | "delivered";

interface GlobalWithWebkitAudio {
  AudioContext?: typeof AudioContext;
  webkitAudioContext?: typeof AudioContext;
}

interface AmbienceGraph {
  bus: GainNode;
  sources: AudioScheduledSourceNode[];
  nodes: AudioNode[];
}

const FADE_SECONDS = 0.4;
const MASTER_LEVEL = 0.32;
const AMBIENCE_LEVEL = 0.65;
const CUE_COOLDOWN_MS = 55;

function resolveAudioContext(): (typeof AudioContext) | null {
  const scope = globalThis as unknown as GlobalWithWebkitAudio;
  return scope.AudioContext ?? scope.webkitAudioContext ?? null;
}

/** Deterministic pseudo-random sequence so noise buffers are repeatable and pleasant. */
function fillNoiseBuffer(buffer: AudioBuffer, warmPink: boolean): void {
  const channel = buffer.getChannelData(0);
  let seed = warmPink ? 0x51a7c3d9 : 0x2f9b6e13;
  let b0 = 0;
  let b1 = 0;
  let b2 = 0;
  for (let index = 0; index < channel.length; index += 1) {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    const white = (seed / 0xffffffff) * 2 - 1;
    if (warmPink) {
      b0 = 0.997 * b0 + white * 0.029;
      b1 = 0.985 * b1 + white * 0.032;
      b2 = 0.95 * b2 + white * 0.048;
      channel[index] = Math.max(-1, Math.min(1, (b0 + b1 + b2 + white * 0.04) * 2.2));
    } else {
      channel[index] = white;
    }
  }
}

export class FactorySoundscape {
  private _enabled = false;
  private _disposed = false;
  private ctx: AudioContext | null = null;
  private masterGain: GainNode | null = null;
  private outputNode: AudioNode | null = null;
  private ambience: AmbienceGraph | null = null;
  private pinkNoise: AudioBuffer | null = null;
  private whiteNoise: AudioBuffer | null = null;
  private suspendTimer: ReturnType<typeof setTimeout> | null = null;
  private readonly lastCueMs = new Map<CueName, number>();

  /** Whether sound output is currently enabled (defaults to false). */
  get enabled(): boolean {
    return this._enabled;
  }

  /** Enable or disable the procedural soundscape with a smooth 0.4s gain ramp. */
  setEnabled(on: boolean): void {
    if (this._disposed || on === this._enabled) return;
    this._enabled = on;
    this.clearSuspendTimer();

    if (on) {
      const ctx = this.ensureContext();
      if (!ctx || !this.masterGain) return;
      if (ctx.state === "suspended") {
        void ctx.resume().catch(() => undefined);
      }
      const now = ctx.currentTime;
      this.masterGain.gain.cancelScheduledValues(now);
      this.masterGain.gain.setValueAtTime(this.masterGain.gain.value, now);
      this.masterGain.gain.linearRampToValueAtTime(MASTER_LEVEL, now + FADE_SECONDS);
      return;
    }

    if (!this.ctx || !this.masterGain) return;
    const ctx = this.ctx;
    const now = ctx.currentTime;
    this.masterGain.gain.cancelScheduledValues(now);
    this.masterGain.gain.setValueAtTime(this.masterGain.gain.value, now);
    this.masterGain.gain.linearRampToValueAtTime(0, now + FADE_SECONDS);
    this.suspendTimer = setTimeout(() => {
      this.suspendTimer = null;
      if (!this._enabled && !this._disposed && this.ctx && this.ctx.state === "running") {
        void this.ctx.suspend().catch(() => undefined);
      }
    }, Math.ceil((FADE_SECONDS + 0.06) * 1000));
  }

  /** Molten forge pour: warm low resonance paired with a sweeping steam-slag hiss. */
  playForgePour(): void {
    const ready = this.prepareCue("forgePour");
    if (!ready) return;
    const { ctx, dest, now } = ready;

    // Sweeping slag hiss
    const hiss = this.createNoiseSource(ctx, true);
    const band = ctx.createBiquadFilter();
    band.type = "bandpass";
    band.Q.setValueAtTime(1.4, now);
    band.frequency.setValueAtTime(860, now);
    band.frequency.exponentialRampToValueAtTime(2450, now + 0.16);
    band.frequency.exponentialRampToValueAtTime(640, now + 0.68);

    const hissGain = ctx.createGain();
    hissGain.gain.setValueAtTime(0.0001, now);
    hissGain.gain.linearRampToValueAtTime(0.16, now + 0.07);
    hissGain.gain.exponentialRampToValueAtTime(0.0001, now + 0.72);

    hiss.connect(band).connect(hissGain).connect(dest);
    hiss.start(now);
    hiss.stop(now + 0.75);

    // Warm crucible low-frequency pour body
    const body = ctx.createOscillator();
    body.type = "triangle";
    body.frequency.setValueAtTime(98, now);
    body.frequency.exponentialRampToValueAtTime(64, now + 0.56);

    const low = ctx.createBiquadFilter();
    low.type = "lowpass";
    low.frequency.setValueAtTime(240, now);

    const bodyGain = ctx.createGain();
    bodyGain.gain.setValueAtTime(0.0001, now);
    bodyGain.gain.linearRampToValueAtTime(0.14, now + 0.05);
    bodyGain.gain.exponentialRampToValueAtTime(0.0001, now + 0.6);

    body.connect(low).connect(bodyGain).connect(dest);
    body.start(now);
    body.stop(now + 0.62);
  }

  /** Tactile brass linotype matrix click-clack for syntax and code assembly beats. */
  playLinotypeClack(): void {
    const ready = this.prepareCue("linotypeClack");
    if (!ready) return;
    const { ctx, dest, now } = ready;

    const hits: readonly [number, number, number, number][] = [
      [0, 1520, 620, 0.14],
      [0.048, 1140, 490, 0.095],
    ];

    for (const [offset, startHz, endHz, peak] of hits) {
      const t = now + offset;

      const click = this.createNoiseSource(ctx, false);
      const bp = ctx.createBiquadFilter();
      bp.type = "bandpass";
      bp.frequency.setValueAtTime(2450, t);
      bp.Q.setValueAtTime(2.6, t);

      const clickGain = ctx.createGain();
      clickGain.gain.setValueAtTime(0.0001, t);
      clickGain.gain.linearRampToValueAtTime(peak, t + 0.004);
      clickGain.gain.exponentialRampToValueAtTime(0.0001, t + 0.024);

      click.connect(bp).connect(clickGain).connect(dest);
      click.start(t);
      click.stop(t + 0.03);

      const lever = ctx.createOscillator();
      lever.type = "triangle";
      lever.frequency.setValueAtTime(startHz, t);
      lever.frequency.exponentialRampToValueAtTime(endHz, t + 0.036);

      const leverGain = ctx.createGain();
      leverGain.gain.setValueAtTime(0.0001, t);
      leverGain.gain.linearRampToValueAtTime(peak * 0.72, t + 0.003);
      leverGain.gain.exponentialRampToValueAtTime(0.0001, t + 0.042);

      lever.connect(leverGain).connect(dest);
      lever.start(t);
      lever.stop(t + 0.048);
    }
  }

  /** Electric arc-welding sizzle with rapid micro-crackles and subtle transformer hum. */
  playWeldingCrackle(): void {
    const ready = this.prepareCue("weldingCrackle");
    if (!ready) return;
    const { ctx, dest, now } = ready;

    const sparks: readonly [number, number, number][] = [
      [0.0, 3400, 0.09],
      [0.042, 4600, 0.12],
      [0.095, 2900, 0.075],
      [0.148, 5100, 0.11],
      [0.215, 3700, 0.085],
      [0.278, 4300, 0.065],
    ];

    for (const [offset, freq, peak] of sparks) {
      const t = now + offset;
      const noise = this.createNoiseSource(ctx, false);
      const hp = ctx.createBiquadFilter();
      hp.type = "bandpass";
      hp.frequency.setValueAtTime(freq, t);
      hp.Q.setValueAtTime(3.2, t);

      const gain = ctx.createGain();
      gain.gain.setValueAtTime(0.0001, t);
      gain.gain.linearRampToValueAtTime(peak, t + 0.004);
      gain.gain.exponentialRampToValueAtTime(0.0001, t + 0.038);

      noise.connect(hp).connect(gain).connect(dest);
      noise.start(t);
      noise.stop(t + 0.044);
    }

    const hum = ctx.createOscillator();
    hum.type = "sawtooth";
    hum.frequency.setValueAtTime(120, now);

    const humFilter = ctx.createBiquadFilter();
    humFilter.type = "lowpass";
    humFilter.frequency.setValueAtTime(280, now);

    const humGain = ctx.createGain();
    humGain.gain.setValueAtTime(0.0001, now);
    humGain.gain.linearRampToValueAtTime(0.045, now + 0.03);
    humGain.gain.exponentialRampToValueAtTime(0.0001, now + 0.34);

    hum.connect(humFilter).connect(humGain).connect(dest);
    hum.start(now);
    hum.stop(now + 0.36);
  }

  /** Warm emerald harmonic chime signalling a passed verification check. */
  playCheckPassed(): void {
    const ready = this.prepareCue("checkPassed");
    if (!ready) return;
    const { ctx, dest, now } = ready;

    const filter = ctx.createBiquadFilter();
    filter.type = "lowpass";
    filter.frequency.setValueAtTime(3600, now);
    filter.connect(dest);

    const notes: readonly [number, number, number, number][] = [
      [0.0, 587.33, 0.11, 0.72],
      [0.07, 739.99, 0.095, 0.78],
      [0.14, 880.0, 0.11, 0.92],
      [0.18, 1174.66, 0.055, 0.85],
    ];

    for (const [offset, freq, peak, duration] of notes) {
      const t = now + offset;
      const osc = ctx.createOscillator();
      osc.type = "sine";
      osc.frequency.setValueAtTime(freq, t);

      const shimmer = ctx.createOscillator();
      shimmer.type = "triangle";
      shimmer.frequency.setValueAtTime(freq * 2, t);

      const gain = ctx.createGain();
      gain.gain.setValueAtTime(0.0001, t);
      gain.gain.linearRampToValueAtTime(peak, t + 0.016);
      gain.gain.exponentialRampToValueAtTime(0.0001, t + duration);

      const shimmerGain = ctx.createGain();
      shimmerGain.gain.setValueAtTime(0.18, t);

      osc.connect(gain);
      shimmer.connect(shimmerGain).connect(gain);
      gain.connect(filter);

      osc.start(t);
      shimmer.start(t);
      osc.stop(t + duration + 0.03);
      shimmer.stop(t + duration + 0.03);
    }
  }

  /** Damped brass warning thud for a failed check or test retry. */
  playCheckFailed(): void {
    const ready = this.prepareCue("checkFailed");
    if (!ready) return;
    const { ctx, dest, now } = ready;

    const lp = ctx.createBiquadFilter();
    lp.type = "lowpass";
    lp.frequency.setValueAtTime(520, now);
    lp.connect(dest);

    const strikes: readonly [number, number, number, number][] = [
      [0.0, 174.61, 124.0, 0.16],
      [0.0, 233.08, 168.0, 0.08],
      [0.14, 146.83, 108.0, 0.13],
    ];

    for (const [offset, startHz, endHz, peak] of strikes) {
      const t = now + offset;
      const osc = ctx.createOscillator();
      osc.type = "triangle";
      osc.frequency.setValueAtTime(startHz, t);
      osc.frequency.exponentialRampToValueAtTime(endHz, t + 0.24);

      const gain = ctx.createGain();
      gain.gain.setValueAtTime(0.0001, t);
      gain.gain.linearRampToValueAtTime(peak, t + 0.01);
      gain.gain.exponentialRampToValueAtTime(0.0001, t + 0.28);

      osc.connect(gain).connect(lp);
      osc.start(t);
      osc.stop(t + 0.31);
    }

    const thump = this.createNoiseSource(ctx, true);
    const thumpGain = ctx.createGain();
    thumpGain.gain.setValueAtTime(0.0001, now);
    thumpGain.gain.linearRampToValueAtTime(0.09, now + 0.008);
    thumpGain.gain.exponentialRampToValueAtTime(0.0001, now + 0.09);

    thump.connect(thumpGain).connect(lp);
    thump.start(now);
    thump.stop(now + 0.11);
  }

  /** Gentle warm brass bell pulse when an order waits for human approval (`state === "question"`). */
  playApprovalPulse(): void {
    const ready = this.prepareCue("approvalPulse");
    if (!ready) return;
    const { ctx, dest, now } = ready;

    const lp = ctx.createBiquadFilter();
    lp.type = "lowpass";
    lp.frequency.setValueAtTime(2600, now);
    lp.connect(dest);

    const partials: readonly [number, number, number][] = [
      [392.0, 0.14, 1.32],
      [784.0, 0.055, 0.92],
      [948.0, 0.032, 0.42],
      [1176.0, 0.028, 0.65],
    ];

    for (const [freq, peak, decay] of partials) {
      const osc = ctx.createOscillator();
      osc.type = "sine";
      osc.frequency.setValueAtTime(freq, now);

      const gain = ctx.createGain();
      gain.gain.setValueAtTime(0.0001, now);
      gain.gain.linearRampToValueAtTime(peak, now + 0.018);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + decay);

      osc.connect(gain).connect(lp);
      osc.start(now);
      osc.stop(now + decay + 0.04);
    }
  }

  /** Satisfying pneumatic lock latch followed by a warm resolving delivery chord. */
  playDelivered(): void {
    const ready = this.prepareCue("delivered");
    if (!ready) return;
    const { ctx, dest, now } = ready;

    // Phase 1: Pneumatic air release + solid mechanical lock thump
    const air = this.createNoiseSource(ctx, false);
    const airFilter = ctx.createBiquadFilter();
    airFilter.type = "bandpass";
    airFilter.Q.setValueAtTime(1.3, now);
    airFilter.frequency.setValueAtTime(1950, now);
    airFilter.frequency.exponentialRampToValueAtTime(680, now + 0.16);

    const airGain = ctx.createGain();
    airGain.gain.setValueAtTime(0.0001, now);
    airGain.gain.linearRampToValueAtTime(0.11, now + 0.012);
    airGain.gain.exponentialRampToValueAtTime(0.0001, now + 0.18);

    air.connect(airFilter).connect(airGain).connect(dest);
    air.start(now);
    air.stop(now + 0.2);

    const latch = ctx.createOscillator();
    latch.type = "sine";
    latch.frequency.setValueAtTime(118, now + 0.04);
    latch.frequency.exponentialRampToValueAtTime(52, now + 0.14);

    const latchGain = ctx.createGain();
    latchGain.gain.setValueAtTime(0.0001, now + 0.04);
    latchGain.gain.linearRampToValueAtTime(0.18, now + 0.05);
    latchGain.gain.exponentialRampToValueAtTime(0.0001, now + 0.16);

    latch.connect(latchGain).connect(dest);
    latch.start(now + 0.04);
    latch.stop(now + 0.18);

    // Phase 2: Warm resolving harmonic chord (C major add9)
    const chordFilter = ctx.createBiquadFilter();
    chordFilter.type = "lowpass";
    chordFilter.frequency.setValueAtTime(2800, now + 0.14);
    chordFilter.connect(dest);

    const chord: readonly [number, number, number][] = [
      [261.63, 0.095, 1.15],
      [329.63, 0.08, 1.1],
      [392.0, 0.085, 1.18],
      [587.33, 0.055, 1.05],
    ];

    const chordStart = now + 0.14;
    for (const [freq, peak, duration] of chord) {
      const osc = ctx.createOscillator();
      osc.type = "triangle";
      osc.frequency.setValueAtTime(freq, chordStart);

      const gain = ctx.createGain();
      gain.gain.setValueAtTime(0.0001, chordStart);
      gain.gain.linearRampToValueAtTime(peak, chordStart + 0.045);
      gain.gain.exponentialRampToValueAtTime(0.0001, chordStart + duration);

      osc.connect(gain).connect(chordFilter);
      osc.start(chordStart);
      osc.stop(chordStart + duration + 0.04);
    }
  }

  /** Safely stop continuous oscillators, disconnect graph nodes, and close `AudioContext`. */
  dispose(): void {
    if (this._disposed) return;
    this._disposed = true;
    this._enabled = false;
    this.clearSuspendTimer();

    if (this.ambience) {
      for (const source of this.ambience.sources) {
        try {
          source.stop();
        } catch {
          // Source was already stopped or never started.
        }
      }
      for (const node of this.ambience.nodes) {
        try {
          node.disconnect();
        } catch {
          // Ignore disconnect errors on already-detached nodes.
        }
      }
      this.ambience = null;
    }

    if (this.masterGain) {
      try {
        this.masterGain.disconnect();
      } catch {
        // Ignore disconnect errors during teardown.
      }
      this.masterGain = null;
    }

    if (this.outputNode) {
      try {
        this.outputNode.disconnect();
      } catch {
        // Ignore disconnect errors during teardown.
      }
      this.outputNode = null;
    }

    this.pinkNoise = null;
    this.whiteNoise = null;
    this.lastCueMs.clear();

    const ctx = this.ctx;
    this.ctx = null;
    if (ctx && ctx.state !== "closed") {
      try {
        void ctx.close().catch(() => undefined);
      } catch {
        // Ignore close errors in partially-stubbed environments.
      }
    }
  }

  private clearSuspendTimer(): void {
    if (this.suspendTimer !== null) {
      clearTimeout(this.suspendTimer);
      this.suspendTimer = null;
    }
  }

  private ensureContext(): AudioContext | null {
    if (this._disposed) return null;
    if (this.ctx) return this.ctx;

    const Ctor = resolveAudioContext();
    if (!Ctor) return null;

    let ctx: AudioContext;
    try {
      ctx = new Ctor();
    } catch {
      return null;
    }

    const masterGain = ctx.createGain();
    masterGain.gain.setValueAtTime(0, ctx.currentTime);

    let destination: AudioNode = ctx.destination;
    if (typeof ctx.createDynamicsCompressor === "function") {
      const limiter = ctx.createDynamicsCompressor();
      limiter.threshold.setValueAtTime(-16, ctx.currentTime);
      limiter.knee.setValueAtTime(18, ctx.currentTime);
      limiter.ratio.setValueAtTime(4, ctx.currentTime);
      limiter.attack.setValueAtTime(0.01, ctx.currentTime);
      limiter.release.setValueAtTime(0.18, ctx.currentTime);
      limiter.connect(ctx.destination);
      destination = limiter;
      this.outputNode = limiter;
    }

    masterGain.connect(destination);
    this.ctx = ctx;
    this.masterGain = masterGain;
    this.ambience = this.buildAmbience(ctx, masterGain);
    return ctx;
  }

  private buildAmbience(ctx: AudioContext, masterGain: GainNode): AmbienceGraph {
    const now = ctx.currentTime;
    const bus = ctx.createGain();
    bus.gain.setValueAtTime(AMBIENCE_LEVEL, now);
    bus.connect(masterGain);

    const sources: AudioScheduledSourceNode[] = [];
    const nodes: AudioNode[] = [bus];

    // 1. Subterranean warm furnace rumble (two detuned low tones + low-passed pink noise)
    const rumbleFilter = ctx.createBiquadFilter();
    rumbleFilter.type = "lowpass";
    rumbleFilter.frequency.setValueAtTime(108, now);
    rumbleFilter.Q.setValueAtTime(1.15, now);

    const rumbleGain = ctx.createGain();
    rumbleGain.gain.setValueAtTime(0.18, now);

    const baseOsc = ctx.createOscillator();
    baseOsc.type = "sine";
    baseOsc.frequency.setValueAtTime(46, now);

    const fifthOsc = ctx.createOscillator();
    fifthOsc.type = "triangle";
    fifthOsc.frequency.setValueAtTime(69, now);

    const fifthGain = ctx.createGain();
    fifthGain.gain.setValueAtTime(0.32, now);

    const rumbleNoise = this.createNoiseSource(ctx, true, true);
    const rumbleNoiseGain = ctx.createGain();
    rumbleNoiseGain.gain.setValueAtTime(0.42, now);

    const rumbleLfo = ctx.createOscillator();
    rumbleLfo.type = "sine";
    rumbleLfo.frequency.setValueAtTime(0.17, now);

    const rumbleLfoDepth = ctx.createGain();
    rumbleLfoDepth.gain.setValueAtTime(16, now);

    rumbleLfo.connect(rumbleLfoDepth).connect(rumbleFilter.frequency);
    baseOsc.connect(rumbleFilter);
    fifthOsc.connect(fifthGain).connect(rumbleFilter);
    rumbleNoise.connect(rumbleNoiseGain).connect(rumbleFilter);
    rumbleFilter.connect(rumbleGain).connect(bus);

    baseOsc.start(now);
    fifthOsc.start(now);
    rumbleNoise.start(now);
    rumbleLfo.start(now);

    sources.push(baseOsc, fifthOsc, rumbleNoise, rumbleLfo);
    nodes.push(
      rumbleFilter,
      rumbleGain,
      baseOsc,
      fifthOsc,
      fifthGain,
      rumbleNoise,
      rumbleNoiseGain,
      rumbleLfo,
      rumbleLfoDepth,
    );

    // 2. Distant airy steam hiss (gentle bandpass + lowpass ceiling with slow breathing LFO)
    const steamNoise = this.createNoiseSource(ctx, true, true);
    const steamBand = ctx.createBiquadFilter();
    steamBand.type = "bandpass";
    steamBand.frequency.setValueAtTime(1450, now);
    steamBand.Q.setValueAtTime(0.9, now);

    const steamCeiling = ctx.createBiquadFilter();
    steamCeiling.type = "lowpass";
    steamCeiling.frequency.setValueAtTime(3100, now);

    const steamGain = ctx.createGain();
    steamGain.gain.setValueAtTime(0.022, now);

    const steamLfo = ctx.createOscillator();
    steamLfo.type = "sine";
    steamLfo.frequency.setValueAtTime(0.09, now);

    const steamLfoDepth = ctx.createGain();
    steamLfoDepth.gain.setValueAtTime(0.008, now);

    steamLfo.connect(steamLfoDepth).connect(steamGain.gain);
    steamNoise.connect(steamBand).connect(steamCeiling).connect(steamGain).connect(bus);

    steamNoise.start(now);
    steamLfo.start(now);

    sources.push(steamNoise, steamLfo);
    nodes.push(steamNoise, steamBand, steamCeiling, steamGain, steamLfo, steamLfoDepth);

    return { bus, sources, nodes };
  }

  private createNoiseSource(ctx: AudioContext, warmPink: boolean, loop = false): AudioBufferSourceNode {
    const buffer = this.getNoiseBuffer(ctx, warmPink);
    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.loop = loop;
    return source;
  }

  private getNoiseBuffer(ctx: AudioContext, warmPink: boolean): AudioBuffer {
    const existing = warmPink ? this.pinkNoise : this.whiteNoise;
    if (existing) return existing;
    const length = Math.max(1, Math.floor(ctx.sampleRate * 2));
    const buffer = ctx.createBuffer(1, length, ctx.sampleRate);
    fillNoiseBuffer(buffer, warmPink);
    if (warmPink) this.pinkNoise = buffer;
    else this.whiteNoise = buffer;
    return buffer;
  }

  private prepareCue(cue: CueName): { ctx: AudioContext; dest: GainNode; now: number } | null {
    if (!this._enabled || this._disposed) return null;
    const ctx = this.ctx;
    const dest = this.masterGain;
    if (!ctx || !dest || ctx.state !== "running") return null;

    const wallMs = Date.now();
    const prev = this.lastCueMs.get(cue) ?? -Infinity;
    if (wallMs - prev < CUE_COOLDOWN_MS) return null;
    this.lastCueMs.set(cue, wallMs);

    return { ctx, dest, now: ctx.currentTime };
  }
}
