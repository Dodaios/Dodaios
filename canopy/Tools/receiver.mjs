// Exercise the exact web player's signalling and native WebRTC decoder. A
// plain video sink replaces the view. No browser or desktop is controlled.
import wrtc from "@roamhq/wrtc";
import { writeFile } from "node:fs/promises";
import { setTimeout as delay } from "node:timers/promises";
import { Channel } from "../Portal/video.js";

const port = Number(process.argv[2]);
if (!Number.isInteger(port) || port < 1024 || port > 65535 || port === 7820)
  throw Error("Use an isolated test port");
const origin = "http://127.0.0.1:" + port;
const get = globalThis.fetch;
globalThis.location = new URL(origin);
globalThis.fetch = (path, args) =>
  get(new URL(path, origin), { ...args, headers: { ...args?.headers, Origin: origin } });
globalThis.RTCPeerConnection = wrtc.RTCPeerConnection;
globalThis.MediaStream = wrtc.MediaStream;

let sink,
  callback,
  peer,
  reason = "",
  first = 0;
let readout = {};
const started = performance.now();
const results = {
  samples: [],
  frames: 0,
  changed: 0,
  dimensions: [],
  views: [],
  decodedCodec: "",
  hello: false,
  ready: false,
};
const preferred = process.argv[4] || "";
if (preferred && !["AV1", "VP9", "VP8", "H264"].includes(preferred)) throw Error("Unknown codec");
globalThis.RTCRtpReceiver = wrtc.RTCRtpReceiver;
if (preferred) {
  globalThis.RTCPeerConnection = class extends wrtc.RTCPeerConnection {
    async createAnswer(options) {
      const codecs = wrtc.RTCRtpReceiver.getCapabilities("video").codecs;
      if (!codecs.some((c) => c.mimeType === "video/" + preferred)) throw Error("Unavailable codec");
      const order = codecs.filter(
        (c) =>
          c.mimeType === "video/" + preferred ||
          ["video/rtx", "video/red", "video/ulpfec"].includes(c.mimeType),
      );
      for (const item of this.getTransceivers()) {
        if (item.receiver.track.kind === "video") item.setCodecPreferences(order);
      }
      return super.createAnswer(options);
    }
  };
}
async function inspect() {
  if (!peer?.peer) return;
  const stats = await peer.peer.getStats();
  for (const metric of stats.values()) {
    if (metric.type !== "inbound-rtp" || !metric.codecId) continue;
    results.decodedCodec = stats.get(metric.codecId)?.mimeType || "";
    results.received = metric.packetsReceived;
    results.lost = metric.packetsLost;
    const pulse = { ms: Math.round(performance.now() - started), received: results.frames };
    for (const key of [
      "framesDecoded",
      "framesReceived",
      "framesDropped",
      "keyFramesDecoded",
      "packetsReceived",
      "packetsLost",
      "nackCount",
      "pliCount",
      "firCount",
      "freezeCount",
      "totalDecodeTime",
      "bytesReceived",
      "jitterBufferDelay",
      "jitterBufferEmittedCount",
      "framesPerSecond",
      "decoderImplementation",
    ]) {
      if (metric[key] !== undefined) pulse[key] = metric[key];
    }
    results.samples.push(pulse);
  }
}
let interval;

let previous = "";
const output = {
  set srcObject(media) {
    if (sink) {
      sink.stop();
      sink = null;
    }
    if (!media) return;
    const [track] = media.getVideoTracks();
    sink = new wrtc.nonstandard.RTCVideoSink(track);
    sink.onframe = ({ frame }) => {
      if (!first) {
        first = performance.now();
        results.firstMs = Math.round(first - started);
      }
      results.frames++;
      results.dimensions = [frame.width, frame.height];
      // Check visual activity without writing any video or conversation text.
      let h = 0;
      for (let i = 84; i < frame.width * frame.height; i += 3311) h = (h * 31 + frame.data[i]) >>> 0;
      if (previous !== "") results.changed += Number(h !== previous);
      previous = h;
      const present = callback;
      callback = null;
      present?.(performance.now(), {
        presentedFrames: results.frames,
        width: frame.width,
        height: frame.height,
      });
    };
  },
  async play() {},
  requestVideoFrameCallback(f) {
    callback = f;
    return 5;
  },
  cancelVideoFrameCallback() {
    callback = null;
  },
};
function update(e) {
  if (e.type === "status") results.hello = !!e.installed;
  if (e.type === "stats") {
    readout = e;
    results.ready = !!e.ready;
    if (
      ["home", "model", "seat", "code", "print", "atrium"].includes(e.view) &&
      !results.views.includes(e.view)
    )
      results.views.push(e.view);
  }
}
async function wait(until, seconds = 12) {
  const limit = performance.now() + seconds * 1000;
  while (!until()) {
    if (reason) throw new Error(reason);
    if (performance.now() > limit) throw new Error("timeout");
    await delay(50);
  }
}
let outcome = 0;
try {
  peer = new Channel(
    output,
    update,
    () => {
      results.playing = true;
    },
    (key, err) => {
      reason = key;
      if (err)
        results.failure = [
          err.name,
          String(err.message)
            .replace(/(?:[0-9a-z_-]{15,}|\\s*\\r?\\n.+)/gi, "#")
            .slice(0, 225),
        ];
    },
  );
  const m = await peer.open();
  if (!m.installed) throw new Error("not installed");
  peer.send({ type: "lang", value: "de" });
  await peer.play(0);
  interval = setInterval(
    () =>
      inspect().catch(() => {
        results.unavailable = true;
      }),
    1300,
  );
  peer.stream.addEventListener("message", ({ data }) => {
    const packet = JSON.parse(data);
    if (packet.type === "offer")
      results.remote = [
        ...new Set(
          [...packet.sdp.matchAll(/a=rtpmap:\d+ (VP8|VP9|H264|AV1)\/90000/g)].map((x) => x[1]),
        ),
      ];
  });
  await wait(() => results.frames > 5 && readout.ready, 115);
  const local = peer.peer.localDescription?.sdp || "";
  results.negotiated = [
    ...new Set([...local.matchAll(/a=rtpmap:\d+ (VP8|VP9|H264|AV1)\/90000/g)].map((x) => x[1])),
  ];
  for (const [type, value] of [
    ["view", "home"],
    ["view", "model"],
    ["seat", 0],
    ["code", 0],
    ["view", "print"],
    ["view", "atrium"],
  ]) {
    const before = results.frames;
    peer.send({ type, value, cut: true });
    await wait(() => results.frames > before + 33 && readout.view === (type === "view" ? value : type));
  }
  const stats = await peer.peer.getStats();
  for (const metric of stats.values()) {
    if (metric.type === "inbound-rtp" && metric.codecId) {
      results.decodedCodec = stats.get(metric.codecId)?.mimeType || "";
      results.received = metric.packetsReceived;
      results.lost = metric.packetsLost;
    }
  }
  if (results.changed < 5) throw new Error("no visible update");
} catch (e) {
  outcome = 1;
  results.error = (e?.name || "error") + " " + String(e.message).slice(0, 125);
  results.state = peer?.peer?.connectionState;
} finally {
  clearInterval(interval);
  await inspect().catch(() => {
    results.unavailable = true;
  });
  peer?.dispose();
  results.wallMs = Math.round(performance.now() - started);
  results.fps = first ? Math.round((results.frames * 10000) / (performance.now() - first)) / 10 : 0;
  if (process.argv[3]) await writeFile(process.argv[3], JSON.stringify(results, null, 2));
  console.log(JSON.stringify({ ...results, samples: results.samples.slice(-2) }));
}
process.exit(outcome);
