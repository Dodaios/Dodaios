// Re-schedule the actual player score on a silent, offline Web Audio clock.
// Only a self-contained synthetic game report is accepted, never a desktop track.
import { Score } from "../Portal/audio.js";

export function readEvents(report, seconds) {
  if (
    report?.synthetic !== true ||
    report.error ||
    report.recording !== "received_h264" ||
    report.recorded_frames !== report.decoded_frames ||
    !(report.decoded_frames > 0) ||
    !Number.isFinite(report.elapsed_s) ||
    Math.abs(seconds - report.elapsed_s) > 2 ||
    !Array.isArray(report.stats)
  )
    throw Error("Expected an isolated native recording of this duration");
  const events = [];
  for (const entry of report.stats) {
    if (entry.time_s == null || !entry.ready) continue;
    const { time_s, map, view, time, scene, paused, volumes } = entry;
    if (
      ![time_s, time, scene].every(Number.isFinite) ||
      time_s < 0 ||
      time_s > seconds + 2 ||
      (events.length && time_s < events.at(-1).time_s) ||
      !Number.isInteger(map) ||
      map < 0 ||
      map > 3 ||
      typeof view !== "string" ||
      !/^(?:[a-z]{2,20}|bay[0-2])$/.test(view) ||
      typeof paused !== "boolean" ||
      !Number.isInteger(volumes) ||
      volumes < 0 ||
      volumes > 72
    )
      throw Error("Malformed scene telemetry");
    events.push({ time_s, map, view, time, scene, paused, volumes, ready: true });
  }
  if (events.length < 2 || events[0].time_s > 1 || events.at(-1).time_s < seconds - 2.5)
    throw Error("Incomplete scene telemetry");
  return events;
}

// Run only in this short-lived Node tool. The actual destination, buffers,
// oscillators and parameter curves come from the offline rendering context.
export async function playRecording(ctx, seconds, seed, report) {
  const events = readEvents(report, seconds);
  let now = 0,
    pump,
    interval,
    closed = false;
  const clock = new Proxy(ctx, {
    get(target, key) {
      if (key === "currentTime") return now;
      if (key === "state") return closed ? "closed" : "running";
      if (key === "resume") return async () => {};
      if (key === "close")
        return async () => {
          closed = true;
        };
      const value = Reflect.get(target, key, target);
      return typeof value === "function" ? value.bind(target) : value;
    },
  });
  const player = new Score();
  const saved = Object.getOwnPropertyDescriptor(globalThis, "AudioContext");
  const realInterval = globalThis.setInterval;
  const originalRandom = Math.random;
  player.update(events[0]);
  try {
    globalThis.AudioContext = class {
      constructor() {
        return clock;
      }
    };
    globalThis.setInterval = (callback, ms, ...rest) => {
      if (ms !== 380 || pump) return realInterval(callback, ms, ...rest);
      pump = callback;
      interval = ms / 1000;
      return undefined;
    };
    Math.random = () => ((seed ^ 0x71a1b5) >>> 0) / 0xffffffff;
    if (!(await player.enable(true)) || !pump) throw Error("Player clock did not start");
  } finally {
    globalThis.setInterval = realInterval;
    Math.random = originalRandom;
    if (saved) Object.defineProperty(globalThis, "AudioContext", saved);
    else delete globalThis.AudioContext;
  }
  try {
    let count = events[0].volumes,
      next = interval;
    for (const entry of events) {
      while (next <= entry.time_s) {
        now = next;
        pump();
        next += interval;
      }
      now = entry.time_s;
      player.update(entry);
      if (entry.volumes > count) player.accent("complete");
      count = entry.volumes;
    }
    player.session.graph.master.gain.setTargetAtTime(0, seconds - 2.5, 0.42);
    const mix = await ctx.startRendering();
    return { mix, cues: events.length, locations: [...new Set(events.map((e) => e.map))] };
  } finally {
    closed = true;
    await player.dispose();
  }
}
