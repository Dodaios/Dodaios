import test from "node:test";
import assert from "node:assert/strict";
import { OfflineAudioContext } from "node-web-audio-api";
import { playRecording, readEvents } from "../Tools/recorded_score.mjs";

function route() {
  return {
    synthetic: true,
    recording: "received_h264",
    recorded_frames: 300,
    decoded_frames: 300,
    elapsed_s: 5,
    stats: [0, 1.3, 2.4, 4.7].map((time_s, map) => ({
      time_s,
      map,
      scene: time_s + 3,
      time: 16.5 + map,
      view: "home",
      ready: true,
      paused: false,
      privateText: "OMIT",
      volumes: map === 3 ? 10 : 9,
    })),
  };
}

test("only complete synthetic game reports can supply offline score cues", () => {
  const report = route();
  const clean = readEvents(report, 5);
  assert.equal(clean.length, 4);
  assert.ok(!JSON.stringify(clean).includes("OMIT"));
  for (const change of [
    { error: "stalled" },
    { synthetic: false },
    { recorded_frames: 298 },
    { elapsed_s: 15 },
    { stats: [] },
    { stats: [...report.stats].reverse() },
  ])
    assert.throws(() => readEvents({ ...report, ...change }, 5));
});

test("the three deposition cameras can drive the same score as the other views", () => {
  const report = route();
  for (const [index, view] of ["bay0", "bay1", "bay2"].entries()) {
    report.stats[index].view = view;
  }
  assert.deepEqual(
    readEvents(report, 5).map((cue) => cue.view),
    ["bay0", "bay1", "bay2", "home"],
  );
  for (const value of ["bay3", "bay00", "bay-1", "home0", "bay1/path", "bay2\n"]) {
    report.stats[0].view = value;
    assert.throws(() => readEvents(report, 5), /Malformed scene telemetry/);
  }
});

test("the offline clock drives the native score without opening a device", async () => {
  const random = Math.random,
    interval = globalThis.setInterval,
    context = globalThis.AudioContext;
  const destination = new OfflineAudioContext(2, 240000, 48000);
  const { mix, locations, cues } = await playRecording(destination, 5, 901, route());
  assert.equal(cues, 4);
  assert.deepEqual(locations, [0, 1, 2, 3]);
  assert.equal(mix.numberOfChannels, 2);
  assert.equal(mix.length, 240000);
  assert.ok(mix.getChannelData(0).some((v) => Math.abs(v) > 0.01));
  assert.equal(Math.random, random);
  assert.equal(globalThis.setInterval, interval);
  assert.equal(globalThis.AudioContext, context);
});
