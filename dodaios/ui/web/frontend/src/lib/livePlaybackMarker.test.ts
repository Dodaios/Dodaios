import { afterEach, expect, it, vi } from "vitest";
import { LivePlaybackMarker } from "./livePlaybackMarker";

afterEach(() => vi.restoreAllMocks());

it("correlates delayed PCM and concurrent speech on the local device clock", () => {
  let now = 100;
  vi.spyOn(performance, "now").mockImplementation(() => now);
  const marker = new LivePlaybackMarker();
  marker.arrive(20);
  now = 120;
  const second = marker.arrive(20);
  now = 700;
  marker.speech(true);
  now = 800;
  const ctx = { getOutputTimestamp: () => ({ performanceTime: 800, contextTime: 4 }) } as AudioContext;
  marker.rendered([[second, 3.95, 3.97]], ctx);
  expect(marker.snapshot()).toEqual({
    arrivals: [[1, -700, 20], [2, -680, 20]],
    playback: [[2, -50, -30], [0, -100, 0]],
  });
  marker.speech(false);
  now = 900;
  expect(marker.snapshot().playback.at(-1)).toEqual([0, -200, -100]);
  now += 16_000;
  expect(marker.snapshot()).toEqual({ arrivals: [], playback: [] });
  for (let i = 0; i < 2048; i++) marker.arrive(5);
  expect(marker.snapshot().arrivals).toHaveLength(1024);
});
