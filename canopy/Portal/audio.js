/**
 * Canopy • Long Grain
 *
 * const player = new Score()
 * await player.enable(true)  // From a button gesture. Resolves to the new on/off state.
 * player.update({map, view, scene, paused, time, active, ready})
 * player.accent("arrive" | "complete" | "select")
 * await player.enable(false) // Fade, close the audio device and release samples.
 * player.dispose()           // Also safe before activation. A disposed score stays off.
 *
 * Updates are partial. Scene and time are the station's elapsed seconds and
 * local hour. The score uses the audio clock, so seeking the sun or resuming
 * the scene never seeks a note. No device, samples or timer until activation.
 */

const TAU = 2 * Math.PI;
const hz = (note) => 440 * 2 ** ((note - 69) / 12);
const clamp = (x, a, b) => Math.min(b, Math.max(a, x));
const smooth = (x) => x * x * (3 - 2 * x);
const approach = (param, value, now, seconds) => param.setTargetAtTime(value, now, seconds);

function randomStream(seed) {
  return () => {
    seed ^= seed << 13;
    seed ^= seed >>> 17;
    seed ^= seed << 5;
    return (seed >>> 0) / 4294967296;
  };
}

function gain(ctx, destination, initial = 1) {
  const node = ctx.createGain();
  node.gain.value = initial;
  node.connect(destination);
  return node;
}

function filter(ctx, destination, type, frequency, q) {
  const node = ctx.createBiquadFilter();
  node.type = type;
  node.frequency.value = frequency;
  node.Q.value = q;
  node.connect(destination);
  return node;
}

// A damped resonator per partial. Evaluate the recurrence once, then let
// native buffer sources play the notes around this register for the session.
function partial(out, rate, frequency, amplitude, decay) {
  if (frequency >= rate * 0.46) return;
  const angle = (TAU * frequency) / rate;
  const damping = Math.exp(-1 / (rate * decay));
  const a = 2 * Math.cos(angle) * damping;
  const b = damping * damping;
  const n = Math.min(out.length, Math.ceil(decay * rate * 7.5));
  let x = amplitude * Math.sin(angle),
    y = 0;
  for (let i = 0; i < n; i++) {
    out[i] += x;
    const next = a * x - b * y;
    y = x;
    x = next;
  }
}

function felt(ctx, root) {
  const rate = 24000;
  const low = clamp((75 - root) / 38, 0, 1);
  const buffer = ctx.createBuffer(1, Math.round(rate * (6 + 4 * low)), rate);
  const out = buffer.getChannelData(0);
  const random = randomStream(731 * root + 7);
  const fundamental = hz(root);
  const stiffness = 0.00029 - 0.0002 * low;
  const levels = [0.68, 0.36, 0.19, 0.088, 0.055, 0.032, 0.018, 0.012, 0.009, 0.005, 0.003];

  // Slightly mistuned unisons decay at different rates. The upper partials
  // die away first, leaving a round soundboard resonance after the attack.
  for (let i = 0; i < levels.length; i++) {
    const k = i + 1;
    const f = fundamental * k * Math.sqrt(1 + stiffness * (k * k - 1));
    const tau = (1.45 + low * 1.65) / (1 + 0.34 * i + 0.056 * i * i);
    const level = levels[i] * (0.94 + random() * 0.12);
    partial(out, rate, f, level * 0.62, tau);
    partial(out, rate, f * (1.001 + 0.0009 * random()), level * 0.38, tau * 0.76);
  }
  partial(out, rate, 116 + 9 * random(), 0.035, 0.17);
  partial(out, rate, 314 + 19 * random(), 0.018, 0.065);
  let knock = 0;
  for (let i = 0; i < rate * 0.17; i++) {
    const t = i / rate;
    knock += 0.32 * (random() * 2 - 1 - knock);
    out[i] =
      out[i] * smooth(Math.min(1, t / 0.013)) +
      knock * 0.092 * Math.exp(-t * 64) * Math.min(1, t / 0.002);
  }
  for (let i = 0; i < rate * 0.4; i++) {
    out[out.length - i - 1] *= smooth(i / (rate * 0.4));
  }
  return buffer;
}

// A short timber room, with asymmetric early returns and a darker diffuse tail.
function room(ctx) {
  const rate = ctx.sampleRate;
  const impulse = ctx.createBuffer(2, Math.ceil(rate * 2.45), rate);
  for (let side = 0; side < 2; side++) {
    const out = impulse.getChannelData(side);
    const random = randomStream(81379 + side * 1771);
    let damp = 0,
      energy = 0;
    for (let i = Math.floor(rate * 0.024); i < out.length; i++) {
      const t = i / rate;
      damp += (0.42 / (1 + 1.75 * t)) * (random() * 2 - 1 - damp);
      const sample = damp * Math.min(1, (t - 0.024) * 18) * Math.exp(-3.15 * t);
      out[i] = sample;
      energy += sample * sample;
    }
    const scale = 0.72 / Math.sqrt(energy);
    for (let i = 0; i < out.length; i++) out[i] *= scale;
    [0.017, 0.029, 0.037, 0.055, 0.078].forEach((time, i) => {
      out[Math.round(rate * (time + side * (i % 2 ? -0.003 : 0.002)))] += [
        0.35, -0.22, 0.19, 0.13, -0.09,
      ][i];
    });
  }
  return impulse;
}

function airBuffer(ctx) {
  const rate = 16000,
    overlap = 6400;
  const buffer = ctx.createBuffer(2, 213967, rate);
  for (let side = 0; side < 2; side++) {
    const out = buffer.getChannelData(side);
    const random = randomStream(113297 + 74571 * side);
    const head = new Float32Array(overlap);
    let low = 0,
      mid = 0,
      ground = 0;
    for (let i = 0; i < out.length + overlap; i++) {
      const white = random() * 2 - 1;
      mid += 0.23 * (white - mid);
      low += 0.014 * (white - low);
      ground += 0.002 * (low - ground);
      const sample = 0.19 * white + 0.47 * mid + 1.56 * (low - ground);
      if (i < overlap) head[i] = sample;
      else out[i - overlap] = sample;
    }
    for (let i = 0; i < overlap; i++) {
      const a = smooth(i / overlap);
      const j = out.length - overlap + i;
      out[j] = out[j] * Math.sqrt(1 - a) + head[i] * Math.sqrt(a);
    }
  }
  return buffer;
}

function graph(ctx) {
  const master = gain(ctx, ctx.destination, 0);
  const control = ctx.createDynamicsCompressor();
  control.threshold.value = -15;
  control.knee.value = 12;
  control.ratio.value = 3;
  control.attack.value = 0.014;
  control.release.value = 0.35;
  control.connect(master);
  const bus = filter(ctx, control, "highpass", 37, 0.61);
  const music = gain(ctx, bus);
  const tail = ctx.createConvolver();
  tail.normalize = false;
  tail.buffer = room(ctx);
  music.connect(tail);
  tail.connect(gain(ctx, bus, 0.23));

  const bows = filter(ctx, music, "lowpass", 1840, 0.42);
  const wave = ctx.createPeriodicWave(
    new Float32Array(12),
    Float32Array.of(0, 0.65, 0.24, 0.14, 0.052, 0.085, 0.049, 0.032, 0.022, 0.014, 0.012, 0.006),
    { disableNormalization: true },
  );
  const noise = airBuffer(ctx);
  const wind = [0.7543, 1.0687].map((speed, i) => {
    const level = gain(ctx, bus, 0);
    const tone = filter(ctx, level, "bandpass", i ? 3200 : 295, i ? 0.65 : 0.94);
    const source = ctx.createBufferSource();
    source.buffer = noise;
    source.playbackRate.value = speed;
    source.loop = true;
    source.connect(tone);
    source.start(ctx.currentTime, i * 4.376);
    return { level, tone };
  });
  return { ctx, master, music, bows, wave, wind, noise, bus, keys: new Map() };
}

function jetSound({ ctx, bus, noise }) {
  const engine = gain(ctx, bus, 0);
  const turbine = [0.999, 1.011, 3.98, 9.12].map((multiple, i) => {
    const source = ctx.createOscillator();
    source.type = i < 2 ? "triangle" : "sine";
    source.connect(gain(ctx, engine, i < 2 ? 0.33 : 0.078));
    source.start(ctx.currentTime);
    return { source, multiple };
  });
  const hiss = gain(ctx, engine, 0);
  const jet = ctx.createBufferSource();
  jet.buffer = noise;
  jet.loop = true;
  jet.connect(filter(ctx, hiss, "lowpass", 3300, 0.55));
  jet.start(ctx.currentTime);
  return { engine, turbine, hiss };
}

// Decays and stereo positions belong to individual voices. Finished notes
// detach themselves so a long editing session does not accumulate nodes.
function voice(g, source, destination, pan, at, duration, envelope) {
  const panner = g.ctx.createStereoPanner();
  panner.pan.value = clamp(pan, -1, 1);
  panner.connect(destination);
  const amplitude = gain(g.ctx, panner, 0);
  amplitude.gain.setValueCurveAtTime(envelope, at, duration);
  source.connect(amplitude);
  source.onended = () => {
    source.disconnect();
    amplitude.disconnect();
    panner.disconnect();
  };
  source.start(at);
  source.stop(at + duration + 0.008);
}

function key(g, note, at, velocity, hold, pan = 0) {
  const root = 4 * Math.round(note / 4);
  if (!g.keys.has(root)) g.keys.set(root, felt(g.ctx, root));
  const source = g.ctx.createBufferSource();
  const pitch = 2 ** ((note - root + (g.random() - 0.5) * 0.023) / 12);
  source.buffer = g.keys.get(root);
  source.playbackRate.value = pitch;
  const length = Math.min(hold, source.buffer.duration / pitch - 0.01);
  const envelope = new Float32Array(96);
  const loudness = velocity * (0.94 + g.random() * 0.1);
  for (let i = 0; i < envelope.length; i++) {
    const x = i / (envelope.length - 1);
    envelope[i] = loudness * smooth(Math.min(1, (1 - x) * 2.85));
  }
  voice(g, source, g.music, (note - 58) * 0.014 + pan, at, length, envelope);
}

function bow(g, note, at, length, level, pan) {
  const source = g.ctx.createOscillator();
  source.setPeriodicWave(g.wave);
  source.frequency.value = hz(note);
  const steps = Math.ceil(length * 28);
  const drift = new Float32Array(steps);
  const envelope = new Float32Array(steps);
  const phase = TAU * g.random();
  const bias = (g.random() - 0.5) * 5;
  const speed = 4.3 + g.random() * 0.85;
  const attack = 1.8 + g.random() * 1.45;
  for (let i = 0; i < steps; i++) {
    const t = (i * length) / (steps - 1);
    const breath = Math.sin(phase + 1.33 * t);
    const body = smooth(Math.min(1, t / attack)) * smooth(clamp((length - t) / 3.9, 0, 1));
    drift[i] =
      bias +
      2.7 * Math.sin(phase + 0.96 * t) +
      (2.9 + breath) * body * Math.sin(speed * TAU * t + phase + 1.75 * breath);
    envelope[i] = level * body * (0.89 + 0.075 * breath + 0.035 * Math.sin(t * 3.5 + phase));
  }
  envelope[steps - 1] = 0;
  source.detune.setValueCurveAtTime(drift, at, length);
  voice(g, source, g.bows, pan, at, length, envelope);
}

function patter(g, at, wet) {
  // Distant leaf taps or rain on glazing. Cut a different piece of the
  // continuous air each time, never an alert-tone oscillator.
  const source = g.ctx.createBufferSource();
  source.buffer = g.noise;
  const tone = filter(g.ctx, g.music, "bandpass", 1250 + g.random() * 3060, 2.1);
  const level = gain(g.ctx, tone, 0);
  const a = (wet ? 0.095 : 0.041) * (0.35 + g.random() * 0.65);
  const duration = wet ? 0.06 + g.random() * 0.1 : 0.25 + g.random() * 0.6;
  level.gain.setValueCurveAtTime(
    Float32Array.of(0, a, a * 0.6, a * 0.24, a * 0.1, a * 0.03, 0),
    at,
    duration,
  );
  source.connect(level);
  source.onended = () => {
    source.disconnect();
    tone.disconnect();
    level.disconnect();
  };
  source.start(at, g.random() * 11, duration);
}

// Four inner voices and a set of upper keys for each harmony. Keep a common
// note through the chord change, with the low line moving independently.
const CHORDS = [
  [
    [38, 50, 57, 64],
    [57, 61, 62, 64, 66, 69, 73, 76],
  ], // Dmaj9
  [
    [43, 50, 59, 66],
    [57, 59, 62, 66, 69, 71, 74, 78],
  ], // Gmaj9
  [
    [35, 47, 54, 64],
    [54, 57, 61, 62, 64, 66, 69, 73],
  ], // Bm11
  [
    [33, 45, 59, 62],
    [52, 57, 59, 62, 64, 66, 69, 71],
  ], // A6sus
  [
    [40, 47, 55, 62],
    [55, 59, 62, 64, 66, 67, 71, 74],
  ], // Em9
  [
    [42, 50, 57, 64],
    [54, 57, 61, 62, 64, 66, 69, 73],
  ], // D/F#
  [
    [36, 48, 55, 64],
    [55, 59, 62, 64, 66, 67, 71, 74],
  ], // Cmaj9(#11)
  [
    [45, 52, 59, 66],
    [57, 59, 61, 64, 66, 69, 71, 73],
  ], // A6/9
  [
    [42, 49, 57, 64],
    [54, 57, 61, 64, 66, 68, 69, 73],
  ], // F#m7
  [
    [43, 50, 59, 64],
    [55, 57, 59, 62, 64, 67, 69, 71],
  ], // G6/9
  [
    [33, 50, 57, 66],
    [54, 57, 62, 64, 66, 69, 74, 76],
  ], // D/A
];

const ROUTES = [
  [0, 5, 1, 4, 3, 10, 9, 2, 8, 1, 4, 7],
  [2, 8, 9, 5, 4, 3, 2, 1, 10, 8, 4, 7, 5],
  [9, 6, 10, 4, 1, 0, 3, 4, 6, 9, 5],
  [4, 2, 7, 5, 9, 0, 8, 2, 4, 10, 3],
];
// Start in an open fifth. The rise to A gives way to a falling third and
// a suspended second. Later phrases change its rhythm, register and ending.
const TITLE = [
  [
    0,
    6.9,
    [
      [0.1, 50, 0.23],
      [0.42, 57, 0.14],
      [1.32, 64, 0.22],
      [2.78, 69, 0.235],
      [4.1, 66, 0.19],
      [5.26, 64, 0.13],
    ],
  ],
  [
    1,
    6.3,
    [
      [0.16, 50, 0.13],
      [0.65, 59, 0.18],
      [2.18, 62, 0.17],
      [3.83, 66, 0.15],
      [4.79, 71, 0.18],
    ],
  ],
  [
    2,
    7.8,
    [
      [0.14, 47, 0.2],
      [1.15, 69, 0.16],
      [2.56, 64, 0.19],
      [4.89, 61, 0.14],
    ],
  ],
  [
    3,
    7.2,
    [
      [0.07, 52, 0.14],
      [0.51, 59, 0.16],
      [1.72, 64, 0.18],
      [4.34, 62, 0.15],
    ],
  ],
];

const CONTOURS = [
  [0, 5, 2, 0],
  [0, -3, -5],
  [0, 2, 7, 4],
  [0, -5],
  [0, -2, 3, 7, 5],
];
const RHYTHMS = [
  [0.12, 0.29, 0.41, 0.68, 0.78],
  [0.21, 0.42, 0.62, 0.74, 0.87],
  [0.08, 0.32, 0.5, 0.63, 0.81],
];

function nearest(notes, target, avoid) {
  return notes.reduce((a, b) => {
    const cost = (v) => Math.abs(v - target) + (v === avoid ? 4 : 0);
    return cost(b) < cost(a) ? b : a;
  });
}

function phrase(g, state, at) {
  const opening = TITLE[g.bar];
  const route = ROUTES[state.map];
  const random = g.random;
  let index = opening ? opening[0] : route[g.step % route.length];
  if (!opening) {
    // At a turn in the form, take an occasional alternate route.
    if (g.bar % 4 === 3 && random() < 0.39) g.step += 1;
    if (index === g.chord) index = route[++g.step % route.length];
    g.step++;
  }
  g.chord = index;
  const [chord, notes] = CHORDS[index];
  const length = opening ? opening[1] : 7.6 + random() * 3.2 + (state.paused ? 2 : 0);
  const energy = 0.95 + 0.1 * Math.sin(g.bar * 0.69) + Math.min(state.active, 14) * 0.005;
  chord.forEach((note, i) => {
    const delay = 0.07 + random() * 0.42;
    const level = [0.087, 0.062, 0.052, 0.046][i] * energy;
    bow(g, note, at + delay, length + 2.8 + random(), level, [-0.06, 0.28, -0.37, 0.2][i]);
  });
  // Occasional second desk entering high, a little later and across the room.
  if (!state.paused && (opening || random() < 0.52)) {
    bow(g, chord[3], at + 0.74, length + 1.65, 0.026 * energy, -0.47);
  }

  if (opening) {
    for (const [offset, note, level] of opening[2]) {
      key(g, note, at + offset + random() * 0.035, level, length - offset + 2.9);
      g.melody = note;
    }
  } else if (!state.paused) {
    if (random() < 0.67) key(g, chord[1], at + 0.08 + 0.26 * random(), 0.138, 6.8);
    if (g.bar % 5 !== 3 && random() < (state.ready ? 0.78 : 0.93)) {
      const curve = CONTOURS[(g.bar + Math.floor(random() * 3)) % CONTOURS.length];
      const rhythm = RHYTHMS[Math.floor(random() * RHYTHMS.length)];
      const root = clamp(g.melody + random() * 7 - 3.5, 61, 70);
      const n = Math.min(curve.length, 2 + Math.floor(random() * 4));
      for (let i = 0; i < n; i++) {
        const offset = rhythm[i] * length + (random() - 0.5) * 0.115;
        const note = nearest(notes, root + curve[i], g.melody);
        key(
          g,
          note,
          at + offset,
          (0.13 + 0.05 * random()) * (1 - 0.07 * i),
          Math.min(7.3, length - offset + 2.6),
          0.04 * Math.sin(g.bar),
        );
        g.melody = note;
      }
    }
  }
  g.bar++;
  g.next = at + length;
}

// Frequency and relative energy of the canopy wash and distant detail.
// Every site inherits the same two long, decorrelated beds. Their filters
// glide to the new site without starting a second soundtrack.
const SITES = [
  [295, 2470, 0.052, 0.017], // Wind through needles
  [535, 3940, 0.056, 0.049], // Rain on glass
  [202, 2050, 0.093, 0.037], // Estuary and shore
  [375, 1300, 0.062, 0.019], // Open air under the cable
];

function landscape(g, state, now) {
  const [low, high, bed, air] = SITES[state.map];
  const daylight = 0.5 + 0.5 * Math.cos(((state.time - 13) * TAU) / 24);
  const tidal = state.map === 2;
  const phase = now * (tidal ? 0.86 : 0.31) + 0.22 * Math.sin(state.scene * 0.12);
  const swell = 0.84 + (tidal ? 0.36 : 0.17) * Math.sin(phase) + 0.09 * Math.sin(phase * 0.55);
  const distance = state.view === "model" || state.view === "seat" ? 0.67 : 1;
  const scale = swell * distance * (state.paused ? 0.68 : 1);
  const glide = tidal ? 0.65 : 1.55;
  approach(g.wind[0].tone.frequency, low * (0.86 + swell * 0.2), now, glide);
  approach(g.wind[1].tone.frequency, high * (0.8 + daylight * 0.28), now, glide);
  approach(g.wind[0].level.gain, bed * scale, now, glide);
  approach(g.wind[1].level.gain, air * scale * (0.7 + 0.3 * daylight), now, glide);
  approach(g.bows.frequency, 1300 + daylight * 740 + Math.min(12, state.active) * 32, now, 3.5);
  const title = g.bar < TITLE.length;
  approach(
    g.music.gain,
    (title ? 1 : state.ready ? 0.74 : 0.87) * (state.paused ? 0.55 : 1),
    now,
    title ? 1.5 : 3.2,
  );
  if (!state.paused) {
    if (state.map === 1) {
      const count = 2 + Math.floor(5 * g.random());
      for (let i = 0; i < count; i++) patter(g, now + 0.03 + g.random() * 0.85, true);
    } else if (state.map !== 3 && g.random() < 0.28) {
      patter(g, now + 0.05, false);
    } else if (state.map === 3 && now >= g.cable) {
      const note = CHORDS[g.chord][0][2] + 12;
      bow(g, note, now + 0.25, 7.2, 0.009, 0.52);
      g.cable = now + 17 + 20 * g.random();
    }
  }
  g.weather = now + 0.79;
}

function tick(g, state) {
  if (g.ctx.state !== "running") return;
  const now = g.ctx.currentTime;
  // Skip elapsed scheduling windows after system sleep. Never replay a queue
  // of missed cues or notes on top of each other.
  if (g.next <= now + 0.75) phrase(g, state, Math.max(g.next, now + 0.12));
  if (g.weather <= now) landscape(g, state, now);
}

async function stop(session, fade) {
  const { ctx, graph: g } = session;
  clearInterval(session.timer);
  if (g && ctx.state === "running" && fade) {
    approach(g.master.gain, 0, ctx.currentTime, 0.04);
    await new Promise((resolve) => setTimeout(resolve, 245));
  }
  try {
    if (ctx.state !== "closed") await ctx.close();
  } finally {
    g?.keys.clear();
    session.graph = null;
  }
}

export class Score {
  constructor() {
    this.state = { map: 0, view: "home", scene: 0, paused: false, time: 16.5, active: 0, ready: false };
    this.session = null;
    this.disposed = false;
  }

  get enabled() {
    return this.session?.ctx.state === "running" && Boolean(this.session.graph);
  }

  async enable(on) {
    if (!on || this.disposed) {
      const previous = this.session;
      this.session = null;
      if (previous) await stop(previous, true);
      return false;
    }
    const Context = globalThis.AudioContext || globalThis.webkitAudioContext;
    if (!Context) return false;
    let session = this.session;
    try {
      if (session) {
        if (!session.graph) return await session.ready;
        // A system interruption may suspend audio between gestures. Let the
        // next explicit click resume the same graph without duplicating it.
        if (session.ctx.state !== "running") await session.ctx.resume();
        return this.session === session && this.enabled;
      }
      // Both device creation and resume happen in the caller's gesture.
      session = { ctx: new Context({ latencyHint: "balanced" }), graph: null };
      this.session = session;
      session.ready = this._start(session);
      return await session.ready;
    } catch (error) {
      if (session && this.session !== session) return false;
      if (session) {
        this.session = null;
        await stop(session, false);
      }
      console.warn("Canopy audio could not start", error?.name);
      return false;
    }
  }

  async _start(session) {
    const { ctx } = session;
    await ctx.resume();
    if (session !== this.session || this.disposed) return false;
    if (ctx.state !== "running") throw new Error("Audio is suspended");
    const g = (session.graph = Object.assign(graph(ctx), {
      random: randomStream(0x71a1b5 ^ Math.floor(Math.random() * 0xffffffff)),
      next: ctx.currentTime + 0.14,
      weather: 0,
      cable: 4,
      cue: -Infinity,
      bar: 0,
      step: 0,
      chord: 0,
      melody: 64,
    }));
    approach(g.master.gain, 0.76, ctx.currentTime, 0.38);
    tick(g, this.state);
    session.timer = setInterval(() => tick(g, this.state), 380);
    return true;
  }

  update(snapshot = {}) {
    const s = this.state;
    const { map, view, ready, active, paused } = s;
    if (Number.isInteger(snapshot.map) && SITES[snapshot.map]) s.map = snapshot.map;
    if (typeof snapshot.view === "string") s.view = snapshot.view;
    if (Number.isFinite(snapshot.time)) s.time = clamp(snapshot.time, 0, 24);
    if (Number.isFinite(snapshot.active)) s.active = clamp(snapshot.active, 0, 38);
    if (Number.isFinite(snapshot.scene)) s.scene = snapshot.scene;
    if (typeof snapshot.paused === "boolean") s.paused = snapshot.paused;
    if (typeof snapshot.ready === "boolean") s.ready = snapshot.ready;
    const g = this.session?.graph;
    if (!g) return;
    const f = snapshot.flight;
    const power = f?.power || 0,
      rpm = f?.rpm || 0;
    const audible = s.ready && !s.paused && s.view === "kestrel";
    if (audible && rpm > 0 && !g.jet) g.jet = jetSound(g);
    if (g.jet) {
      const now = g.ctx.currentTime;
      approach(
        g.jet.engine.gain,
        audible ? rpm * (0.066 + 0.12 * power + (f?.boost ? 0.058 : 0)) : 0,
        now,
        0.095,
      );
      approach(g.jet.hiss.gain, 0.3 + power * 1.7 + (f?.boost ? 1.8 : 0), now, 0.09);
      for (const { source, multiple } of g.jet.turbine)
        approach(
          source.frequency,
          (32 + rpm * 66 + power * 59 + (f?.boost ? 17 : 0)) * multiple,
          now,
          0.205,
        );
    }
    if (s.map !== map || s.paused !== paused) g.weather = 0;
    if (s.map !== map || (!ready && s.ready)) this.accent("arrive");
    else if (s.view !== view) this.accent("select");
    else if (s.active > active && g.ctx.currentTime - g.cue > 11) this.accent("arrive");
  }

  accent(kind) {
    const g = this.session?.graph;
    if (!g || this.state.paused || g.ctx.state !== "running") return;
    const now = g.ctx.currentTime;
    if (now - g.cue < 1.75 || !["arrive", "complete", "select"].includes(kind)) return;
    const [chord, notes] = CHORDS[g.chord];
    g.cue = now;
    if (kind === "select") {
      key(g, chord[2], now + 0.04, 0.064, 1.7, -0.13);
    } else if (kind === "arrive") {
      key(g, chord[1], now + 0.05, 0.075, 3.8, -0.12);
      key(g, chord[3], now + 0.47, 0.059, 3.1, 0.12);
    } else {
      key(g, nearest(notes, 69), now + 0.04, 0.072, 2.8, 0.09);
      key(g, nearest(notes, 64), now + 0.64, 0.063, 3.4, -0.1);
    }
  }

  dispose() {
    this.disposed = true;
    return this.enable(false);
  }
}

/** Offline mix of the same instruments for QA footage. The supplied context
 * has no device. No synthetic events are inserted into the simulation. */
export async function renderScore(ctx, seconds, seed = 47029) {
  const g = Object.assign(graph(ctx), {
    random: randomStream(seed),
    next: 0.14,
    weather: 0,
    cable: 4,
    cue: -Infinity,
    bar: 0,
    step: 0,
    chord: 0,
    melody: 64,
  });
  const state = { map: 0, view: "home", scene: 0, paused: false, time: 16.21, active: 13, ready: true };
  g.master.gain.setTargetAtTime(0.77, 0, 0.4);
  while (g.next < seconds - 2.8) phrase(g, state, g.next);
  for (let t = 0; t < seconds; t += 0.8) {
    state.scene = t;
    state.view = t < 14 ? "seat" : t < 21 ? "model" : t < 34 ? "print" : "home";
    landscape(g, state, t);
  }
  g.master.gain.setTargetAtTime(0, seconds - 2.5, 0.51);
  return ctx.startRendering();
}
