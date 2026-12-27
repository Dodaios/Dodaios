/**
 * Synthetic audio graph only. No browser, device, system mixer or file output.
 * Run with node --test Tests/audio.test.mjs. The render measures the dry score
 * before output gain and room effects; it is not a hardware loudness reading.
 */
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

const source = await readFile(new URL("../Portal/audio.js", import.meta.url));
const { Score } = await import("data:text/javascript;base64," + source.toString("base64"));

class Param {
  constructor(value = 0) {
    this.value = value;
    this.targets = [];
  }
  setTargetAtTime(target, at, speed) {
    assert.ok([target, at, speed].every(Number.isFinite) && speed > 0);
    this.targets.push({ target, at, speed });
  }
  setValueCurveAtTime(samples, at, duration) {
    assert.ok(samples.length > 1 && samples.every(Number.isFinite));
    assert.ok(duration > 0 && at >= 0);
    this.curve = { samples, at, duration };
  }
}

class Node {
  constructor(kind, props = {}) {
    this.kind = kind;
    this.outputs = [];
    Object.assign(this, props);
  }
  connect(node) {
    this.outputs.push(node);
    return node;
  }
  disconnect() {
    this.detached = true;
  }
  setPeriodicWave(wave) {
    this.wave = wave;
  }
  start(t, offset = 0, duration = Infinity) {
    assert.ok(t >= 0 && Number.isFinite(t));
    this.at = t;
    this.offset = offset;
    this.end = t + duration;
    if (this.buffer && !this.loop) {
      this.end = Math.min(this.end, t + (this.buffer.duration - offset) / this.playbackRate.value);
    }
  }
  stop(t) {
    this.end = Math.min(t, this.end);
  }
}

class SyntheticGraph {
  constructor() {
    this.sampleRate = 48000;
    this.currentTime = 0;
    this.state = "suspended";
    this.destination = new Node("destination");
    this.sources = [];
    this.buffers = [];
  }
  async resume() {
    this.state = "running";
  }
  async close() {
    this.state = "closed";
  }
  createGain() {
    return new Node("gain", { gain: new Param(1) });
  }
  createBiquadFilter() {
    return new Node("filter", { frequency: new Param(), Q: new Param() });
  }
  createStereoPanner() {
    return new Node("pan", { pan: new Param() });
  }
  createConvolver() {
    return new Node("room");
  }
  createDynamicsCompressor() {
    return new Node("compressor", { threshold: {}, knee: {}, ratio: {}, attack: {}, release: {} });
  }
  createPeriodicWave(real, imag) {
    return { real, imag };
  }
  createBufferSource() {
    const node = new Node("sample", { playbackRate: new Param(1) });
    this.sources.push(node);
    return node;
  }
  createOscillator() {
    const node = new Node("bow", { frequency: new Param(), detune: new Param() });
    this.sources.push(node);
    return node;
  }
  createBuffer(count, n, rate) {
    const channels = Array.from({ length: count }, () => new Float32Array(n));
    const buffer = {
      channels,
      numberOfChannels: count,
      length: n,
      sampleRate: rate,
      duration: n / rate,
      getChannelData(i) {
        return channels[i];
      },
    };
    this.buffers.push(buffer);
    return buffer;
  }
}

function sandbox(t) {
  const timers = new Set(),
    contexts = [];
  const original = {
    AudioContext: globalThis.AudioContext,
    setInterval: globalThis.setInterval,
    clearInterval: globalThis.clearInterval,
  };
  globalThis.AudioContext = class extends SyntheticGraph {
    constructor() {
      super();
      contexts.push(this);
    }
  };
  globalThis.setInterval = (fn) => {
    timers.add(fn);
    return fn;
  };
  globalThis.clearInterval = (id) => timers.delete(id);
  const old = Math.random;
  Math.random = () => 0.327;
  t.after(() => {
    Object.assign(globalThis, original);
    Math.random = old;
  });
  function advance(time) {
    const ctx = contexts.at(-1);
    ctx.currentTime = time;
    for (const fn of timers) fn();
    for (const node of ctx.sources) {
      if (!node.detached && node.end < time) node.onended?.();
    }
  }
  return { timers, contexts, advance };
}

function lerp(samples, pos) {
  const i = Math.floor(pos);
  if (i >= samples.length - 1) return samples.at(-1);
  return samples[i] + (pos - i) * (samples[i + 1] - samples[i]);
}

// Evaluate sample playback, amplitude envelopes, custom harmonic oscillators
// and pitch curves. Skip convolution, dynamics, ambience and output attenuation.
function dry(ctx, seconds) {
  const rate = 16000,
    frames = Math.round(seconds * rate);
  const out = [new Float32Array(frames), new Float32Array(frames)];
  for (const node of ctx.sources) {
    if (node.loop || node.buffer?.numberOfChannels === 2 || node.at >= seconds) continue;
    const gain = node.outputs[0];
    const pan = gain.outputs[0].pan.value;
    const levels = [Math.cos(((pan + 1) * Math.PI) / 4), Math.sin(((pan + 1) * Math.PI) / 4)];
    const { samples, duration } = gain.gain.curve;
    const start = Math.round(node.at * rate);
    const count = Math.min(frames - start, Math.round(duration * rate));
    let phase = 0;
    for (let i = 0; i < count; i++) {
      const t = i / rate,
        fraction = t / duration;
      let value;
      if (node.buffer) {
        const pos = node.buffer.sampleRate * t * node.playbackRate.value;
        value = lerp(node.buffer.channels[0], pos);
      } else {
        const drift = node.detune.curve.samples;
        const cents = lerp(drift, fraction * (drift.length - 1));
        phase += (2 * Math.PI * node.frequency.value * 2 ** (cents / 1200)) / rate;
        value = 0;
        for (let k = 1; k < node.wave.imag.length; k++)
          value += node.wave.imag[k] * Math.sin(k * phase);
      }
      value *= lerp(samples, fraction * (samples.length - 1));
      out[0][start + i] += value * levels[0];
      out[1][start + i] += value * levels[1];
    }
  }
  return out;
}

function stats(channels, from, to) {
  let peak = 0,
    square = 0,
    dc = 0,
    count = 0;
  for (const data of channels) {
    for (let i = from; i < to; i++) {
      peak = Math.max(peak, Math.abs(data[i]));
      square += data[i] * data[i];
      dc += data[i];
      count++;
    }
  }
  return { peak, rms: Math.sqrt(square / count), dc: dc / count };
}

test("opt-in is the only path to an audio context, stop releases everything", async (t) => {
  const { contexts, timers } = sandbox(t);
  const score = new Score();
  score.update({ map: 1, active: 3, scene: 32, ready: true });
  score.accent("arrive");
  assert.equal(score.enabled, false);
  assert.equal(contexts.length, 0);
  assert.equal(timers.size, 0);
  assert.deepEqual(await Promise.all([score.enable(true), score.enable(true)]), [true, true]);
  assert.equal(contexts.length, 1);
  assert.equal(timers.size, 1);
  assert.equal(score.enabled, true);
  contexts[0].state = "suspended";
  assert.equal(score.enabled, false);
  assert.equal(await score.enable(true), true);
  assert.equal(contexts.length, 1);
  assert.equal(timers.size, 1);
  assert.equal(await score.enable(false), false);
  assert.equal(contexts[0].state, "closed");
  assert.equal(timers.size, 0);
  await score.enable(true);
  await score.dispose();
  assert.equal(contexts[1].state, "closed");
  assert.equal(await score.enable(true), false);
  assert.equal(contexts.length, 2);
});

test("flight sound follows spool, power, boost and pause after audio opt-in", async (t) => {
  const { contexts } = sandbox(t);
  const score = new Score();
  const running = {
    view: "kestrel",
    ready: true,
    paused: false,
    flight: { rpm: 1, power: 0.6, boost: false },
  };
  score.update(running);
  assert.equal(contexts.length, 0);
  assert.equal(await score.enable(true), true);
  score.update(running);
  const jet = score.session.graph.jet;
  assert.equal(jet.turbine.length, 4);
  const base = jet.engine.gain.targets.at(-1).target;
  score.update({ ...running, flight: { rpm: 1, power: 0.9, boost: true } });
  assert.equal(score.session.graph.jet, jet);
  assert.ok(jet.engine.gain.targets.at(-1).target > base);
  score.update({ ...running, paused: true });
  assert.equal(jet.engine.gain.targets.at(-1).target, 0);
  await score.dispose();
});

test("device failure resolves concurrent opt-ins without leaving a timer", async (t) => {
  const { timers } = sandbox(t);
  const original = console.warn;
  const warnings = [];
  t.after(() => {
    console.warn = original;
  });
  console.warn = (...args) => warnings.push(args);
  globalThis.AudioContext = class extends SyntheticGraph {
    async resume() {
      throw new Error("device unavailable");
    }
  };
  const score = new Score();
  assert.deepEqual(await Promise.all([score.enable(true), score.enable(true)]), [false, false]);
  assert.equal(score.enabled, false);
  assert.equal(timers.size, 0);
  assert.equal(warnings.length, 1);
  await score.dispose();
});

test("cancel while the device is starting never schedules a cue", async (t) => {
  const { contexts, timers } = sandbox(t);
  const score = new Score();
  const opening = score.enable(true);
  await score.dispose();
  assert.equal(await opening, false);
  assert.equal(timers.size, 0);
  assert.equal(contexts[0].state, "closed");
  assert.equal(contexts[0].sources.length, 0);
});

test("map transitions, cue cooldown and bounded long-session scheduling", async (t) => {
  const { contexts, advance } = sandbox(t);
  const score = new Score();
  await score.enable(true);
  const ctx = contexts[0];
  const before = ctx.sources.length;
  score.accent("complete");
  assert.equal(ctx.sources.length, before + 2);
  for (let i = 0; i < 100; i++) score.accent("select");
  assert.equal(ctx.sources.length, before + 2);
  advance(2);
  score.update({ paused: true });
  const quiet = ctx.sources.length;
  score.accent("complete");
  assert.equal(ctx.sources.length, quiet);
  const beds = ctx.sources.filter((s) => s.loop);
  assert.equal(beds.length, 2);
  let live = 0;
  const frequencies = [];
  for (let i = 6; i < 1800; i++) {
    const map = Math.floor(i / 90) % 4;
    score.update({ map, time: i % 24, ready: true, active: i % 13, paused: false, scene: i * 0.38 });
    advance(i * 0.38);
    if (i % 90 === 3) frequencies.push(beds[0].outputs[0].frequency.targets.at(-1).target);
    live = Math.max(live, ctx.sources.filter((s) => !s.detached).length);
  }
  assert.equal(ctx.sources.filter((s) => s.loop).length, 2);
  assert.ok(Math.max(...frequencies) > Math.min(...frequencies) * 2);
  const samples = ctx.buffers.reduce((bytes, b) => bytes + b.length * b.numberOfChannels * 4, 0);
  t.diagnostic(
    "Peak active sources " + live + ", sample storage " + Math.round(samples / 1024) + " KiB",
  );
  assert.ok(live < 38);
  assert.ok(samples < 16 * 1024 * 1024);
  const previous = ctx.sources.length;
  advance(40000);
  assert.ok(ctx.sources.length - previous < 25);
  await score.dispose();
});

test("dry opening and long-form phrases have clean headroom and decay", async (t) => {
  const { contexts, advance } = sandbox(t);
  const score = new Score();
  score.update({ map: 0, ready: true, time: 16.5, active: 5 });
  await score.enable(true);
  const ctx = contexts[0];
  for (let i = 1; i < 200; i++) advance(0.38 * i);
  const out = dry(ctx, 70);
  const title = stats(out, 0, 27 * 16000);
  const calm = stats(out, 36 * 16000, 70 * 16000);
  for (const [part, data] of Object.entries({ title, calm })) {
    t.diagnostic(
      part +
        " dry level, peak " +
        (20 * Math.log10(data.peak)).toFixed(2) +
        " dBFS, RMS " +
        (20 * Math.log10(data.rms)).toFixed(2) +
        " dBFS",
    );
    assert.ok(data.peak < 0.72 && data.peak > 0.08);
    assert.ok(data.rms > 0.018 && data.rms < 0.18);
    assert.ok(Math.abs(data.dc) < 0.0007);
  }
  assert.ok(calm.rms < title.rms);
  for (const buffer of ctx.buffers) {
    for (const channel of buffer.channels) assert.ok(channel.every(Number.isFinite));
    if (buffer.numberOfChannels === 1) {
      const first = stats(buffer.channels, 0, buffer.sampleRate);
      const tail = stats(buffer.channels, buffer.length - 500, buffer.length);
      assert.ok(tail.rms < first.rms * 0.001);
    }
  }
  await score.dispose();
});
