import assert from "node:assert/strict";
import test from "node:test";
import { needsSoftwareProfile, preferVideo } from "../Portal/video.js";

const offer = [
  "a=rtpmap:51 H264/90000",
  "a=rtpmap:52 AV1/90000",
  "a=rtpmap:53 VP8/90000",
  "a=rtpmap:54 VP9/90000",
].join("\r\n");
const formats = (...names) =>
  names.map((name, i) => ({ mimeType: "video/" + name, clockRate: 90000, profile: i }));
const source = (codecs) => ({
  getCapabilities: (kind) => {
    assert.equal(kind, "video");
    return { codecs };
  },
});
const connection = (setter) => ({
  getTransceivers: () => [
    {
      receiver: { track: { kind: "audio" } },
      setCodecPreferences: () => assert.fail("Audio was modified"),
    },
    { receiver: { track: { kind: "video" } }, setCodecPreferences: setter },
  ],
});

test("4K negotiation uses decoder capabilities and preserves recovery formats", () => {
  const local = formats("VP8", "rtx", "VP9", "H264", "AV1", "H264", "red", "ulpfec", "flexfec-03");
  const original = local.slice();
  let selected;
  assert.equal(
    preferVideo(
      connection((set) => (selected = set)),
      offer,
      source(local),
    ),
    true,
  );
  assert.deepEqual(
    selected.map((item) => item.profile),
    [3, 5, 2, 1, 6, 7, 8],
  );
  assert.ok(selected.every((x) => local.includes(x)));
  assert.deepEqual(local, original);
});

test("the software budget is restricted to VP receivers without H.264", () => {
  assert.equal(needsSoftwareProfile(null), false);
  assert.equal(needsSoftwareProfile(source([])), false);
  assert.equal(needsSoftwareProfile(source(formats("AV1"))), false);
  assert.equal(needsSoftwareProfile(source(formats("VP9", "h264"))), false);
  assert.equal(needsSoftwareProfile(source(formats("VP9", "AV1"))), true);
  assert.equal(needsSoftwareProfile(source(formats("vp8"))), true);
});

test("a receiver without H.264 can negotiate the VP9 software path", () => {
  const local = formats("AV1", "VP9", "rtx");
  let selected;
  assert.equal(
    preferVideo(
      connection((set) => (selected = set)),
      offer,
      source(local),
    ),
    true,
  );
  assert.deepEqual(selected, [local[1], local[2]]);
});

test("retain platform behavior when preference controls or a mutual format are absent", () => {
  const unused = connection(() => assert.fail("Unsupported profile was set"));
  assert.equal(preferVideo(unused, "a=rtpmap:64 AV1/90000", source(formats("VP9", "AV1"))), false);
  assert.equal(preferVideo(unused, offer, source(formats("VP8"))), false);
  assert.equal(preferVideo(unused, offer, null), false);
  assert.equal(preferVideo({}, offer, source(formats("H264"))), false);
  for (const name of [
    "InvalidModificationError",
    "InvalidAccessError",
    "NotSupportedError",
    "InvalidStateError",
  ]) {
    assert.equal(
      preferVideo(
        connection(() => {
          throw new DOMException("unavailable", name);
        }),
        offer,
        source(formats("VP9")),
      ),
      false,
    );
  }
  assert.throws(
    () =>
      preferVideo(
        connection(() => {
          throw new Error("unexpected");
        }),
        offer,
        source(formats("VP9")),
      ),
    /unexpected/,
  );
});
