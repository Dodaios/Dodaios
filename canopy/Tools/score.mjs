// Render a stereo PCM proof from the same Web Audio graph as the player.
import { OfflineAudioContext } from "node-web-audio-api";
import { readFile, writeFile } from "node:fs/promises";
import { renderScore } from "../Portal/audio.js";
import { playRecording } from "./recorded_score.mjs";

const seconds = Number(process.argv[3] || 46.22);
const path = process.argv[2];
if (!path || !Number.isFinite(seconds) || seconds < 3 || seconds > 360)
  throw Error("Supply an output WAV and 3–360 seconds");
const rate = 48000;
const ctx = new OfflineAudioContext(2, Math.ceil(rate * seconds), rate);
const seed = Number(process.argv[4] ?? 47029);
if (!Number.isSafeInteger(seed)) throw Error("The score seed must be an integer");
const replay = process.argv[5]
  ? await playRecording(ctx, seconds, seed, JSON.parse(await readFile(process.argv[5], "utf8")))
  : null;
const mix = replay?.mix ?? (await renderScore(ctx, seconds, seed));
const length = mix.length;
const wav = Buffer.alloc(44 + length * 4);
wav.write("RIFF", 0);
wav.writeUInt32LE(wav.length - 8, 4);
wav.write("WAVEfmt ", 8);
wav.writeUInt32LE(16, 16);
wav.writeUInt16LE(1, 20);
wav.writeUInt16LE(2, 22);
wav.writeUInt32LE(rate, 24);
wav.writeUInt32LE(rate * 4, 28);
wav.writeUInt16LE(4, 32);
wav.writeUInt16LE(16, 34);
wav.write("data", 36);
wav.writeUInt32LE(length * 4, 40);
let max = 0,
  total = 0;
for (let ch = 0; ch < 2; ch++) {
  const src = mix.getChannelData(ch);
  for (let i = 0; i < length; i++) {
    const v = src[i];
    if (!Number.isFinite(v) || Math.abs(v) > 1) throw Error("Invalid sample");
    max = Math.max(max, Math.abs(v));
    total += v * v;
    wav.writeInt16LE(Math.round(32767 * v), 44 + i * 4 + ch * 2);
  }
}
if (max < 0.05) throw Error("Unexpected silence");
await writeFile(path, wav, { flag: "wx" });
console.log(
  JSON.stringify({
    rate,
    cues: replay?.cues,
    locations: replay?.locations,
    seconds,
    samples: length,
    peak: 20 * Math.log10(max),
    rms: 10 * Math.log10(total / (length * 2)),
  }),
);
